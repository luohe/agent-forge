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


@shared_task(queue="agent_app", bind=True, max_retries=3)
def create_agent_app_instance_task(self, app_id: str) -> None:
    """Provision (idempotently) the container instance bound to an AGENT app."""
    from services.agent_node_scheduler import NoAvailableNode

    started_at = time.perf_counter()
    tenant_id = _resolve_tenant_id(app_id)
    if tenant_id is None:
        # App was deleted between signal and execution — nothing to provision.
        logger.info("create_agent_app_instance_task: app %s no longer exists, skipping", app_id)
        return

    service = build_provisioning_instance_service()
    try:
        service.create_instance(app_id=app_id, tenant_id=tenant_id)
    except NoAvailableNode:
        # Non-blocking by design: no online node right now. A later lazy trigger
        # (Preview surface) will retry when a node is available. Do not retry.
        logger.info("create_agent_app_instance_task: no available node for app %s, deferring", app_id)
        return

    elapsed = time.perf_counter() - started_at
    logger.info(click.style(f"Agent app instance provisioned: {app_id} latency: {elapsed:.3f}s", fg="green"))


def _resolve_tenant_id(app_id: str) -> str | None:
    """Re-derive the owning tenant from the trusted apps row (never trust payload)."""
    from sqlalchemy import select

    from core.db.session_factory import session_factory
    from models import App

    with session_factory.create_session() as session:
        return session.scalar(select(App.tenant_id).where(App.id == app_id))


def build_provisioning_instance_service():
    """Assemble an AgentAppInstanceService able to provision (scheduler + node ensure).

    Unlike the Preview surface's read-only service, this one carries a
    ``PgNodeScheduler`` (pick an online node from the ``nodes`` table) and a
    ``node_ensure`` closure that performs the Node Agent cold-start call. The
    closure resolves the picked node's ``internal_url`` from the trusted ``nodes``
    row and drives the sync ``NodeAgentClient.ensure`` — no asyncio here.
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

    def node_ensure(app_id: str, node_id: str, _data_path: str) -> None:
        with session_factory.create_session() as session:
            node = session.get(Node, node_id)
            internal_url = node.internal_url if node is not None else None
        if not internal_url:
            internal_url = getattr(dify_config, "AGENT_NODE_INTERNAL_URL", None)
        if not internal_url:
            raise RuntimeError(f"node {node_id} has no reachable internal_url")
        client = NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url)
        client.ensure(app_id)

    return AgentAppInstanceService(
        session_factory=session_factory.create_session,
        redis_state=RedisRuntimeState(redis_client),
        runtime=None,
        scheduler=PgNodeScheduler(session_factory=session_factory.create_session),
        node_ensure=node_ensure,
    )
