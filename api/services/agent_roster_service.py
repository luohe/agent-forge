"""Agent roster read/detail/binding-resolution for the Console P0 surface.

Scope guard: only workspace-visible, app-backed roster Agents participate.
Workflow-only agents and cross-tenant records are never returned. All access
is bound by the full tenant owner chain; callers never pass an app id in.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.agent import (
    APP_BACKED_AGENT_SOURCES,
    Agent,
    AgentScope,
    AgentStatus,
)
from models.model import App, AppMode


def _roster_conditions(tenant_id: str) -> list:
    return [
        Agent.tenant_id == tenant_id,
        Agent.scope == AgentScope.ROSTER,
        Agent.source.in_(APP_BACKED_AGENT_SOURCES),
        Agent.status == AgentStatus.ACTIVE,
        Agent.app_id.is_not(None),
    ]


def list_roster_agents(
    *,
    session: Session,
    tenant_id: str,
    limit: int,
    page: int,
    sort_by: str,
    name: str | None,
    is_created_by_me: bool,
    account_id: str,
) -> tuple[list[Agent], bool]:
    """Return one page of roster agents plus a has_more flag.

    ``sort_by`` currently orders by last-modified; the parameter is accepted
    for forward compatibility with the roster toolbar.
    """
    conditions = _roster_conditions(tenant_id)
    if name:
        conditions.append(Agent.name.ilike(f"%{name}%"))
    if is_created_by_me:
        conditions.append(Agent.created_by == account_id)

    statement = (
        select(Agent)
        .where(*conditions)
        .order_by(Agent.updated_at.desc())
        .limit(limit + 1)
        .offset((page - 1) * limit)
    )
    rows = list(session.scalars(statement).all())
    has_more = len(rows) > limit
    return rows[:limit], has_more


def get_roster_agent(*, session: Session, tenant_id: str, agent_id: str) -> Agent | None:
    """Load a roster agent under the tenant owner chain, or None if unreachable."""
    return session.scalars(
        select(Agent).where(Agent.id == agent_id, *_roster_conditions(tenant_id))
    ).one_or_none()


def resolve_runtime_app(*, session: Session, tenant_id: str, agent_id: str) -> App | None:
    """Resolve the Agent App bound to a roster agent, server-side only.

    The binding is derived from ``Agent.app_id`` and re-verified against a
    tenant-scoped ``mode=agent`` App. Callers must never supply an app id.
    """
    agent = get_roster_agent(session=session, tenant_id=tenant_id, agent_id=agent_id)
    if agent is None or agent.app_id is None:
        return None
    return session.scalars(
        select(App).where(
            App.id == agent.app_id,
            App.tenant_id == tenant_id,
            App.mode == AppMode.AGENT,
        )
    ).one_or_none()
