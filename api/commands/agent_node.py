"""Agent-node operational commands (reconcile orphan bindings/instances).

Historical/edge leftovers only: the normal delete cascade (binding-release event
handler + remove_app_and_related_data_task with 3 retries) covers ~all deletes;
what remains is best-effort/exception-rollout residue and development-era rows.
This command is the explicit, idempotent escape hatch (same philosophy as the
MySQL switch's manual restore tooling) — dry-run by default, ``--apply`` deletes.
"""

import click
from flask import current_app
from sqlalchemy import delete, select

from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models.agent_app_instance import AgentAppInstance, AgentAppNodeBinding, Node
from models.model import App


def _orphan_bindings(session) -> list[AgentAppNodeBinding]:
    return [
        binding
        for binding in session.scalars(select(AgentAppNodeBinding)).all()
        if session.get(App, binding.app_id) is None
    ]


def _orphan_instances(session) -> list[AgentAppInstance]:
    return [
        instance
        for instance in session.scalars(select(AgentAppInstance)).all()
        if session.get(App, instance.app_id) is None
    ]


def _notify_destroy_best_effort(session, instance: AgentAppInstance) -> str:
    """Tell the node to tear down the orphan container; never raise (best-effort).

    Returns one of: "destroyed" / "skipped(no-node-url)" / "failed(<reason>)".
    """
    from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
    from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
    from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey

    node = session.get(Node, instance.node_id)
    internal_url = node.internal_url if node is not None else None
    if not internal_url:
        return "skipped(no-node-url)"
    try:
        NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url).destroy(
            RuntimeInstanceKey(app_id=instance.app_id, role=instance.runtime_role),
            instance_id=str(instance.id),
            generation=instance.generation,
        )
        return "destroyed"
    except Exception as error:
        return f"failed({type(error).__name__})"


@click.command(
    "reconcile-agent-app-orphans",
    help=(
        "Reconcile agent-app orphans (bindings/instances whose app no longer exists). "
        "Dry-run by default; pass --apply to delete rows and notify nodes to destroy/"
        "the orphan containers (best-effort, idempotent)."
    ),
)
@click.option("--apply", is_flag=True, default=False, help="Delete orphan rows (dry-run unless set).")
def reconcile_agent_app_orphans(apply: bool):
    """Idempotent orphan sweep for agent_app_node_bindings / agent_app_instances."""
    if current_app is None:  # pragma: no cover — commands always run under app context
        raise RuntimeError("flask app context required")

    with session_factory.create_session() as session:
        bindings = _orphan_bindings(session)
        instances = _orphan_instances(session)

        click.echo(
            click.style(
                f"orphan bindings: {len(bindings)}, orphan instances: {len(instances)}"
                + ("" if apply else "  (dry-run; re-run with --apply to delete)"),
                fg="yellow" if (bindings or instances) else "green",
            )
        )
        for binding in bindings:
            click.echo(
                f"  binding  app={binding.app_id} node={binding.node_id} tenant={binding.tenant_id}"
                f" created_at={binding.created_at}"
            )
        for instance in instances:
            click.echo(
                f"  instance app={instance.app_id} role={instance.runtime_role.value}"
                f" node={instance.node_id} status={instance.status.value} id={instance.id}"
            )

        if not apply:
            return

        destroyed = skipped = failed = 0
        now = naive_utc_now()
        for instance in instances:
            outcome = _notify_destroy_best_effort(session, instance)
            if outcome == "destroyed":
                destroyed += 1
            elif outcome.startswith("skipped"):
                skipped += 1
            else:
                failed += 1
            session.execute(delete(AgentAppInstance).where(AgentAppInstance.id == instance.id))
        for binding in bindings:
            session.execute(delete(AgentAppNodeBinding).where(AgentAppNodeBinding.app_id == binding.app_id))
        session.commit()

        click.echo(
            click.style(
                f"applied at {now.isoformat()}: removed {len(instances)} instance row(s),"
                f" {len(bindings)} binding row(s); node destroy: {destroyed} ok /"
                f" {skipped} skipped(no-url) / {failed} failed(see above)",
                fg="green" if failed == 0 else "yellow",
            )
        )
