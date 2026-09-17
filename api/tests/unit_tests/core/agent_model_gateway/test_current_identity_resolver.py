from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy import Engine, event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, sessionmaker

from core.agent_model_gateway.adapters.current_identity import TrustedCurrentIdentityResolver
from core.agent_model_gateway.contracts import RuntimeModelIdentity, RuntimeRole, RuntimeType
from core.agent_model_gateway.errors import RuntimeIdentityStale
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole as PersistedRuntimeRole
from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource, AgentStatus
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus
from models.agent_config_entities import AgentSoulConfig
from models.enums import AppStatus
from models.model import App, AppMode


def _identity(**overrides: object) -> RuntimeModelIdentity:
    values = {
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime_type": RuntimeType.CLAUDE,
        "runtime_role": RuntimeRole.PUBLISHED,
        "instance_id": "instance-1",
        "generation": 3,
        "logical_models": ("logical-claude",),
        "policy_version": 7,
        "config_source_id": "snapshot-1",
        "config_fingerprint": "fingerprint-1",
    }
    values.update(cast("dict[str, Any]", overrides))
    return RuntimeModelIdentity.model_validate(values)


class _RowResult:
    def __init__(self, value: object) -> None:
        self._value = value

    def one_or_none(self) -> object:
        return self._value


class _InspectingSession:
    def __init__(self, row: object) -> None:
        self._row = row
        self.sql: list[str] = []

    def execute(self, statement: Any) -> _RowResult:
        self.sql.append(str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
        return _RowResult(self._row)


@contextmanager
def _session_factory(session: _InspectingSession):
    yield session


def _resolver_session_factory(session: _InspectingSession) -> Callable[[], AbstractContextManager[Session]]:
    return cast("Callable[[], AbstractContextManager[Session]]", lambda: _session_factory(session))


def _valid_row() -> tuple[object, object, object, object]:
    return (
        SimpleNamespace(id="instance-1", tenant_id="tenant-1", app_id="app-1", runtime_role="published", generation=3),
        SimpleNamespace(id="app-1", tenant_id="tenant-1"),
        SimpleNamespace(id="agent-1"),
        SimpleNamespace(
            id="snapshot-2",
            version=8,
            config_snapshot_dict={"model": "ignored"},
        ),
    )


def test_resolver_rebuilds_identity_and_queries_complete_owner_boundary() -> None:
    session = _InspectingSession(_valid_row())
    resolver = TrustedCurrentIdentityResolver(
        session_factory=_resolver_session_factory(session),
        logical_model_id="logical-claude",
        fingerprint=lambda _config: "fingerprint-2",
    )

    current = resolver.resolve(_identity())

    assert current == _identity(policy_version=8, config_source_id="snapshot-2", config_fingerprint="fingerprint-2")
    assert len(session.sql) == 1
    statement_sql = session.sql[0]
    assert "JOIN apps ON apps.id = agent_app_instances.app_id" in statement_sql
    assert "JOIN agents ON agents.app_id = agent_app_instances.app_id" in statement_sql
    assert (
        "JOIN agent_config_snapshots ON agent_config_snapshots.id = agents.active_config_snapshot_id" in statement_sql
    )
    assert "agent_app_instances.tenant_id = 'tenant-1'" in statement_sql
    assert "agent_app_instances.generation = 3" in statement_sql
    assert "agent_app_instances.status IN ('ready', 'running', 'stopped')" in statement_sql
    assert "apps.id = 'app-1'" in statement_sql
    assert "apps.tenant_id = 'tenant-1'" in statement_sql
    assert "apps.mode = 'agent'" in statement_sql
    assert "apps.status = 'normal'" in statement_sql
    assert "agents.id = 'agent-1'" in statement_sql
    assert "agents.tenant_id = 'tenant-1'" in statement_sql
    assert "agents.app_id = 'app-1'" in statement_sql
    assert "agents.scope = 'roster'" in statement_sql
    assert "agents.source IN ('agent_app', 'imported')" in statement_sql
    assert "agents.status = 'active'" in statement_sql
    assert "agents.active_config_has_model IS true" in statement_sql
    assert "agents.active_config_is_published IS true" in statement_sql
    assert "agent_config_snapshots.id = agents.active_config_snapshot_id" in statement_sql
    assert "agent_config_snapshots.tenant_id = 'tenant-1'" in statement_sql
    assert "agent_config_snapshots.agent_id = 'agent-1'" in statement_sql


def test_resolver_fails_closed_when_serviceable_instance_query_misses() -> None:
    session = _InspectingSession(None)
    resolver = TrustedCurrentIdentityResolver(
        session_factory=_resolver_session_factory(session),
        logical_model_id="logical-claude",
    )

    with pytest.raises(RuntimeIdentityStale):
        resolver.resolve(_identity(tenant_id="forged-tenant"))

    assert "agent_app_instances.tenant_id = 'forged-tenant'" in session.sql[0]


def _seed_current_identity(
    session_factory: sessionmaker[Session],
    *,
    scope: AgentScope = AgentScope.ROSTER,
    source: AgentSource = AgentSource.AGENT_APP,
    agent_status: AgentStatus = AgentStatus.ACTIVE,
    app_status: AppStatus = AppStatus.NORMAL,
    instance_status: AppInstanceStatus = AppInstanceStatus.READY,
) -> None:
    snapshot = AgentConfigSnapshot(
        id="snapshot-2",
        tenant_id="tenant-1",
        agent_id="agent-1",
        version=8,
        config_snapshot=AgentSoulConfig(),
    )
    with session_factory() as session:
        session.add_all(
            [
                App(
                    id="app-1",
                    tenant_id="tenant-1",
                    name="Gateway Agent",
                    description="",
                    mode=AppMode.AGENT,
                    status=app_status,
                    enable_site=True,
                    enable_api=True,
                    max_active_requests=0,
                ),
                snapshot,
                Agent(
                    id="agent-1",
                    tenant_id="tenant-1",
                    name="Gateway Agent",
                    description="",
                    role="",
                    scope=scope,
                    source=source,
                    app_id="app-1",
                    active_config_snapshot_id=snapshot.id,
                    active_config_has_model=True,
                    active_config_is_published=True,
                    status=agent_status,
                ),
                AgentAppInstance(
                    id="instance-1",
                    tenant_id="tenant-1",
                    app_id="app-1",
                    runtime_role=PersistedRuntimeRole.PUBLISHED,
                    node_id="node-1",
                    status=instance_status,
                    generation=3,
                    local_data_path="/tmp/agent-model-gateway/app-1/published",
                ),
            ]
        )
        session.commit()


def test_resolver_executes_one_statement_against_real_database(
    sqlite_session_factory: sessionmaker[Session],
    sqlite_engine: Engine,
) -> None:
    _seed_current_identity(sqlite_session_factory)
    resolver = TrustedCurrentIdentityResolver(
        session_factory=sqlite_session_factory,
        logical_model_id="logical-claude",
        fingerprint=lambda _config: "fingerprint-2",
    )
    statements: list[str] = []

    def capture_statement(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(sqlite_engine, "before_cursor_execute", capture_statement)
    try:
        current = resolver.resolve(_identity())
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", capture_statement)

    assert current == _identity(policy_version=8, config_source_id="snapshot-2", config_fingerprint="fingerprint-2")
    assert len(statements) == 1


def test_resolver_does_not_match_old_snapshot_after_active_config_switch(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    _seed_current_identity(sqlite_session_factory)
    with sqlite_session_factory() as session:
        current_snapshot = AgentConfigSnapshot(
            id="snapshot-current",
            tenant_id="tenant-1",
            agent_id="agent-1",
            version=9,
            config_snapshot=AgentSoulConfig(),
        )
        agent = session.execute(select(Agent).where(Agent.id == "agent-1")).scalar_one()
        agent.active_config_snapshot_id = current_snapshot.id
        session.add(current_snapshot)
        session.commit()

    resolver = TrustedCurrentIdentityResolver(
        session_factory=sqlite_session_factory,
        logical_model_id="logical-claude",
    )

    current = resolver.resolve(_identity(config_source_id="snapshot-old"))

    assert current.config_source_id == "snapshot-current"
    assert current.policy_version == 9


@pytest.mark.parametrize(
    ("seed_overrides", "identity_overrides"),
    [
        ({"scope": AgentScope.WORKFLOW_ONLY}, {}),
        ({"source": AgentSource.WORKFLOW}, {}),
        ({"agent_status": AgentStatus.ARCHIVED}, {}),
        ({"instance_status": AppInstanceStatus.UNAVAILABLE}, {}),
        ({}, {"tenant_id": "tenant-2"}),
        ({}, {"runtime_role": RuntimeRole.PREVIEW}),
        ({}, {"generation": 4}),
    ],
    ids=[
        "scope",
        "source",
        "agent-status",
        "instance-status",
        "tenant",
        "role",
        "generation",
    ],
)
def test_resolver_rejects_non_current_identity_with_real_database(
    sqlite_session_factory: sessionmaker[Session],
    seed_overrides: dict[str, object],
    identity_overrides: dict[str, object],
) -> None:
    _seed_current_identity(sqlite_session_factory, **cast("dict[str, Any]", seed_overrides))
    resolver = TrustedCurrentIdentityResolver(
        session_factory=sqlite_session_factory,
        logical_model_id="logical-claude",
    )

    with pytest.raises(RuntimeIdentityStale):
        resolver.resolve(_identity(**identity_overrides))
