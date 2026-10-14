from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from sqlalchemy.orm import Session, sessionmaker

from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.adapters.sql_runtime_model import CurrentRuntimeModelResolver
from core.agent_sdk.node.model_proxy.contracts import RuntimePhysicalIdentity
from core.agent_sdk.node.model_proxy.errors import RuntimeModelUnavailableError
from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource, AgentStatus
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from models.agent_config_entities import AgentSoulConfig, AgentSoulModelConfig, AgentSoulModelCredentialRef
from models.enums import AppStatus
from models.model import App, AppMode

TENANT_ID = "00000000-0000-0000-0000-000000000001"
APP_ID = "00000000-0000-0000-0000-000000000002"
AGENT_ID = "00000000-0000-0000-0000-000000000003"
SNAPSHOT_ID = "00000000-0000-0000-0000-000000000004"
INSTANCE_ID = "00000000-0000-0000-0000-000000000005"
CREDENTIAL_ID = "00000000-0000-0000-0000-000000000006"
NODE_ID = "node-a"


def _config(
    *, credential_id: str | None = CREDENTIAL_ID, provider: str = "langgenius/anthropic/anthropic"
) -> AgentSoulConfig:
    return AgentSoulConfig(
        model=AgentSoulModelConfig(
            plugin_id="langgenius/anthropic",
            model_provider="langgenius/anthropic/anthropic",
            model="claude-sonnet-4",
            credential_ref=AgentSoulModelCredentialRef(type="provider", id=credential_id, provider=provider),
        )
    )


def _persist_owner_chain(session: Session, *, role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimePhysicalIdentity:
    config = _config()
    session.add(
        App(
            id=APP_ID,
            tenant_id=TENANT_ID,
            name="runtime app",
            description="",
            mode=AppMode.AGENT,
            status=AppStatus.NORMAL,
            enable_site=True,
            enable_api=True,
        )
    )
    session.add(Node(node_id=NODE_ID, status=NodeStatus.ONLINE))
    session.add(
        Agent(
            id=AGENT_ID,
            tenant_id=TENANT_ID,
            name="runtime agent",
            scope=AgentScope.ROSTER,
            source=AgentSource.AGENT_APP,
            app_id=APP_ID,
            active_config_snapshot_id=SNAPSHOT_ID,
            active_config_has_model=True,
            active_config_is_published=role is RuntimeRole.PUBLISHED,
            status=AgentStatus.ACTIVE,
        )
    )
    session.add(
        AgentConfigSnapshot(
            id=SNAPSHOT_ID,
            tenant_id=TENANT_ID,
            agent_id=AGENT_ID,
            version=1,
            config_snapshot=config,
        )
    )
    session.add(
        AgentAppInstance(
            id=INSTANCE_ID,
            tenant_id=TENANT_ID,
            app_id=APP_ID,
            runtime_role=role.value,
            node_id=NODE_ID,
            status=AppInstanceStatus.RUNNING,
            generation=7,
            local_data_path="/data/runtime",
            applied_config_source_kind="active_snapshot",
            applied_config_source_id=SNAPSHOT_ID,
            applied_config_fingerprint=config_fingerprint(config.model_dump(mode="json")),
        )
    )
    session.commit()
    return RuntimePhysicalIdentity(NODE_ID, APP_ID, role, INSTANCE_ID, 7)


def _resolve(factory: sessionmaker[Session], identity: RuntimePhysicalIdentity):
    return asyncio.run(CurrentRuntimeModelResolver(session_factory=factory).resolve(identity))


@pytest.mark.parametrize("role", [RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED])
def test_real_sqlite_join_resolves_current_preview_and_published_runtime(
    sqlite_session: Session, sqlite_session_factory: sessionmaker[Session], role: RuntimeRole
) -> None:
    identity = _persist_owner_chain(sqlite_session, role=role)

    resolved = _resolve(sqlite_session_factory, identity)

    assert resolved.instance_id == INSTANCE_ID
    assert resolved.generation == 7
    assert resolved.snapshot_id == SNAPSHOT_ID
    assert resolved.provider == "langgenius/anthropic/anthropic"
    assert resolved.credential_ref == CREDENTIAL_ID


@pytest.mark.parametrize(
    ("mutate", "identity_change"),
    [
        (lambda session: setattr(session.get(Node, NODE_ID), "status", NodeStatus.OFFLINE), None),
        (lambda session: setattr(session.get(App, APP_ID), "mode", AppMode.CHAT), None),
        (lambda session: setattr(session.get(Agent, AGENT_ID), "status", AgentStatus.ARCHIVED), None),
        (
            lambda session: setattr(session.get(AgentAppInstance, INSTANCE_ID), "status", AppInstanceStatus.STOPPED),
            None,
        ),
        (lambda session: None, {"generation": 8}),
        (
            lambda session: setattr(session.get(AgentAppInstance, INSTANCE_ID), "applied_config_fingerprint", "stale"),
            None,
        ),
    ],
)
def test_real_sqlite_join_rejects_inactive_or_stale_owner_chain(
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
    mutate,
    identity_change,
) -> None:
    identity = _persist_owner_chain(sqlite_session)
    mutate(sqlite_session)
    sqlite_session.commit()
    if identity_change:
        identity = replace(identity, **identity_change)

    with pytest.raises(RuntimeModelUnavailableError):
        _resolve(sqlite_session_factory, identity)


@pytest.mark.parametrize(
    "credential_ref",
    [
        None,
        AgentSoulModelCredentialRef(type="provider", id=None, provider="anthropic"),
        AgentSoulModelCredentialRef(type="provider", id=CREDENTIAL_ID, provider="openai"),
    ],
)
def test_real_sqlite_join_rejects_missing_or_mismatched_credential_ref(
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
    credential_ref: AgentSoulModelCredentialRef | None,
) -> None:
    identity = _persist_owner_chain(sqlite_session)
    snapshot = sqlite_session.get(AgentConfigSnapshot, SNAPSHOT_ID)
    snapshot.config_snapshot = AgentSoulConfig(
        model=AgentSoulModelConfig(
            plugin_id="langgenius/anthropic",
            model_provider="anthropic",
            model="claude-sonnet-4",
            credential_ref=credential_ref,
        )
    )
    instance = sqlite_session.get(AgentAppInstance, INSTANCE_ID)
    instance.applied_config_fingerprint = config_fingerprint(snapshot.config_snapshot.model_dump(mode="json"))
    sqlite_session.commit()

    with pytest.raises(RuntimeModelUnavailableError):
        _resolve(sqlite_session_factory, identity)


def test_real_sqlite_join_rejects_published_role_without_runnable_snapshot(
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    identity = _persist_owner_chain(sqlite_session, role=RuntimeRole.PUBLISHED)
    agent = sqlite_session.get(Agent, AGENT_ID)
    agent.active_config_has_model = False
    sqlite_session.commit()

    with pytest.raises(RuntimeModelUnavailableError):
        _resolve(sqlite_session_factory, identity)


def test_real_sqlite_join_keeps_published_model_when_draft_flag_is_dirty(
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    identity = _persist_owner_chain(sqlite_session, role=RuntimeRole.PUBLISHED)
    agent = sqlite_session.get(Agent, AGENT_ID)
    agent.active_config_is_published = False
    sqlite_session.commit()

    resolved = _resolve(sqlite_session_factory, identity)

    assert resolved.snapshot_id == SNAPSHOT_ID
    assert resolved.credential_ref == CREDENTIAL_ID
