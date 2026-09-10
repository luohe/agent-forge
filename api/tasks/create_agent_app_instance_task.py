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

import logging
import time

import click
from celery import shared_task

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

    service = build_provisioning_instance_service()
    try:
        service.create_instance(app_id=app_id, tenant_id=tenant_id, runtime_role=role)
    except NoAvailableNode:
        # Non-blocking by design: no online node right now. A later lazy trigger
        # (Preview surface) will retry when a node is available. Do not retry.
        logger.info("create_agent_app_instance_task: no available node for app %s, deferring", app_id)
        return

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


def _load_agent_config(app_id: str, tenant_id: str):
    """Load the bound Agent's active config snapshot for an app, or None.

    Runs the same owner chain as the readiness gate: app (tenant-scoped) → bound
    agent → active config snapshot. Returns the persisted ``AgentSoulConfig`` or
    ``None`` when the app has no bound agent / no active snapshot (nothing to
    inject — provisioning falls back to a bare ensure).
    """
    snapshot = _load_active_snapshot(app_id, tenant_id)
    return snapshot.config_snapshot if snapshot is not None else None


def _load_active_snapshot(app_id: str, tenant_id: str):
    """Load the bound Agent's active ``AgentConfigSnapshot`` row for an app, or None.

    Same owner chain as ``_load_agent_config`` (app → bound agent → active
    snapshot), but returns the snapshot *row* so callers can read its identity
    (id) and version alongside the config body. Tenant boundary is enforced by
    scoping the app lookup to ``tenant_id`` (never trust an ambient value).
    """
    from sqlalchemy import select

    from core.db.session_factory import session_factory
    from models import App
    from models.agent import AgentConfigSnapshot

    with session_factory.create_session() as session:
        app = session.scalar(select(App).where(App.id == app_id, App.tenant_id == tenant_id))
        if app is None:
            return None
        agent = app.agent_app_binding_with_session(session=session)
        if agent is None or not agent.active_config_snapshot_id:
            return None
        return session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)


def _resolve_credentials(tenant_id: str, model_config):
    """Resolve the tenant's Anthropic-compatible credentials for this model.

    Uses the tenant-scoped credential store (same path the legacy worker used),
    so the container runs on the tenant's own credential rather than the shared
    node-level key (决策 3a). Returns the resolved
    :class:`AnthropicRuntimeCredentials` (carrying either an ``api_key`` for the
    official Anthropic provider or an ``auth_token`` for a compatible gateway).
    Raises ``CredentialNotFoundError`` when unresolved.
    """
    from core.agent_sdk.credentials import get_anthropic_runtime_credentials

    return get_anthropic_runtime_credentials(
        tenant_id=tenant_id,
        provider=model_config.model_provider,
        model=model_config.model,
    )


def resolve_runtime_env(*, app_id: str, tenant_id: str) -> dict[str, str] | None:
    """Resolve the per-agent container env increment for provisioning, or None.

    Best-effort: an app with no runnable config, or a tenant with no resolvable
    Anthropic credential, yields ``None`` so the container cold-starts on its
    node-level fallback env (first-phase behavior) rather than failing to
    provision. The readiness gate on the send path still surfaces the config gap
    to the user; provisioning must not be the thing that breaks.
    """
    from core.agent_sdk.config_injection import build_runtime_env
    from core.agent_sdk.exceptions import CredentialNotFoundError

    config = _load_agent_config(app_id, tenant_id)
    if config is None or config.model is None or not config.model.model:
        logger.info("resolve_runtime_env: app %s has no runnable config, bare ensure", app_id)
        return None
    try:
        credentials = _resolve_credentials(tenant_id, config.model)
    except CredentialNotFoundError:
        logger.info("resolve_runtime_env: no Anthropic credential for app %s, bare ensure", app_id)
        return None
    return build_runtime_env(
        config=config,
        api_key=credentials.api_key,
        api_url=credentials.api_url,
        auth_token=credentials.auth_token,
    )


def resolve_applied_config(*, app_id: str, tenant_id: str):
    """Resolve the config identity actually injected into the container, or None.

    Deliberately independent of :func:`resolve_runtime_env`: it fingerprints the
    active snapshot's config body (the SAME dict, via the SAME shared function the
    request resolver uses), so ``applied == desired`` for an unchanged config —
    *regardless of whether credentials resolved*. A missing credential degrades
    env injection to a bare ensure, but the config still exists and its
    fingerprint must still be recorded; otherwise ``applied(None) != desired``
    would rebuild the container on every request forever (the drift loop trap).

    Returns ``None`` only when there is genuinely no config to apply (no bound
    agent / no active snapshot) — a bare ensure with no fingerprint to write.
    """
    from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
    from services.agent_app_instance_service import AppliedConfigIdentity

    snapshot = _load_active_snapshot(app_id, tenant_id)
    if snapshot is None:
        return None
    return AppliedConfigIdentity(
        source_kind="active_snapshot",
        source_id=str(snapshot.id),
        fingerprint=config_fingerprint(snapshot.config_snapshot_dict),
    )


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

    def node_ensure(operation):
        if not operation.is_current():
            return None
        tenant_id = _resolve_tenant_id(operation.key.app_id)
        runtime_env = resolve_runtime_env(app_id=operation.key.app_id, tenant_id=tenant_id) if tenant_id else None
        applied_config = resolve_applied_config(app_id=operation.key.app_id, tenant_id=tenant_id) if tenant_id else None
        if not operation.is_current():
            return None
        client = client_factory(operation.node_id)
        client.ensure(
            operation.key,
            instance_id=operation.instance_id,
            generation=operation.generation,
            local_data_path=operation.local_data_path,
            runtime_env=runtime_env,
        )
        return applied_config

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
    from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
    from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
    from core.db.session_factory import session_factory
    from extensions.ext_redis import redis_client
    from models import Node
    from services.agent_app_instance_service import AgentAppInstanceService
    from services.agent_node_scheduler import PgNodeScheduler

    def client_factory(node_id: str) -> NodeAgentClient:
        with session_factory.create_session() as session:
            node = session.get(Node, node_id)
            internal_url = node.internal_url if node is not None else None
        if not internal_url:
            internal_url = getattr(dify_config, "AGENT_NODE_INTERNAL_URL", None)
        if not internal_url:
            raise RuntimeError(f"node {node_id} has no reachable internal_url")
        return NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url)

    return AgentAppInstanceService(
        session_factory=session_factory.create_session,
        redis_state=RedisRuntimeState(redis_client),
        runtime=None,
        scheduler=PgNodeScheduler(session_factory=session_factory.create_session),
        node_ensure=_make_node_ensure(client_factory=client_factory),
        node_recreate=_make_node_recreate(client_factory=client_factory),
        apps_root=dify_config.AGENT_NODE_APPS_ROOT,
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
    tenant_id = _resolve_tenant_id(app_id)
    if tenant_id is None:
        # App was deleted between save and execution — nothing to rebuild.
        logger.info("refresh_agent_app_instance_config_task: app %s no longer exists, skipping", app_id)
        return

    service = build_provisioning_instance_service()
    try:
        service.refresh_config(app_id=app_id, tenant_id=tenant_id, runtime_role=role)
    except NoAvailableNode:
        # Non-blocking: no online node right now. A later lazy trigger rebuilds.
        logger.info("refresh_agent_app_instance_config_task: no available node for app %s, deferring", app_id)
        return
