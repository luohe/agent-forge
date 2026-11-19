"""App container runtime metadata models.

Authoritative data contract:
``docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-data.md`` and
``docs/action/需求开发/05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md`` §7.

PostgreSQL is the source of truth only for low-frequency binding/status metadata:
which node an App runs on, its lifecycle status, and the local data path. It never
stores Claude session bodies, tool results, uploaded file contents, or per-turn
records (those live on the node local disk under ``claude/`` and ``workspace/``).

High-frequency volatile fields (heartbeat, disk/cpu/mem, active_apps,
``last_active_at``, ``runtime_url``, current model, ``storage_bytes``) are written
to Redis with a TTL and deliberately kept out of these tables. If Redis is lost,
the system degrades to "node awaiting re-heartbeat, instance awaiting rebuild"
while the DB binding is preserved.
"""

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import BigInteger, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from libs.datetime_utils import naive_utc_now

from .base import Base, DefaultFieldsMixin
from .types import EnumText, StringUUID


class NodeStatus(StrEnum):
    """Coarse availability of a runtime node.

    Fine-grained health (heartbeat freshness, resource watermarks) lives in
    Redis; this column only records the durable online/offline decision.
    """

    ONLINE = "online"
    OFFLINE = "offline"


class ServiceState(StrEnum):
    """Admin offline switch for a logical node (agent-node-logical-binding FR-5).

    Orthogonal to ``NodeStatus`` (which records binding online/offline): ``serving``
    means the bound physical node may serve its apps; ``offline`` stops service
    (apps become unavailable) for maintenance/换机, without unbinding. Never
    overwritten by node registration/heartbeat.
    """

    SERVING = "serving"
    OFFLINE = "offline"


class AppInstanceStatus(StrEnum):
    """Lifecycle state of one App's container runtime instance.

    Drives the Preview surface error codes (``app_instance_unavailable`` /
    ``app_instance_maintenance``) and the maintenance scans that reap
    ``unavailable`` / ``deleting`` rows.
    """

    # Node Agent is creating the local directories / running container self-check.
    INITIALIZING = "initializing"
    # Directories provisioned and self-check passed; container torn down until first use.
    READY = "ready"
    # A container is currently running for this App.
    RUNNING = "running"
    # Container idle-stopped; local directories retained, rebuilt on next request.
    STOPPED = "stopped"
    # Bound node offline / unhealthy; messages, files, and delete fail with 409.
    UNAVAILABLE = "unavailable"
    # Over-quota maintenance mode; workspace reads and cleanup remain available.
    MAINTENANCE = "maintenance"
    # App deletion in progress (container + local directory teardown).
    DELETING = "deleting"


class Node(Base):
    """Runtime node registry: a **logical** node (agent-node-logical-binding).

    ``node_id`` is the logical node id — the stable anchor apps bind to, created
    by an admin and immutable after creation. ``physical_node_id`` is the bound
    real node's resource identity (NULL = unbound). ``internal_url`` is the bound
    physical's self-reported address and may change. Heartbeat time, disk/cpu/mem
    watermarks, and active-app counts are volatile and written to Redis, not here.
    """

    __tablename__ = "nodes"
    __table_args__ = (
        sa.PrimaryKeyConstraint("node_id", name="node_pkey"),
        # 1:1 binding: at most one logical node may bind a given physical node id.
        # NULLs (unbound nodes) are not constrained by the unique index.
        sa.Index("uq_nodes_physical_node_id", "physical_node_id", unique=True),
    )

    node_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    internal_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[NodeStatus] = mapped_column(
        EnumText(NodeStatus, length=32),
        nullable=False,
        default=NodeStatus.OFFLINE,
        server_default=sa.text("'offline'"),
    )
    # Per-node business config, control-plane CRUD owned (agent-node-logical-binding
    # FR-1) — no longer reported by the node at registration. Comma-separated tenant
    # ids, empty = all tenants; NULL max_apps = unlimited; NULL display_name falls
    # back to node_id.
    allowed_tenants: Mapped[str] = mapped_column(
        String(1024),
        nullable=False,
        default="",
        server_default=sa.text("''"),
    )
    max_apps: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Physical attachment: the bound real node's resource identity (NULL = unbound).
    # Written by bind/unbind only, never by the node's own registration.
    physical_node_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Admin offline switch (FR-5): serving/offline. Reset to serving on bind.
    service_state: Mapped[ServiceState] = mapped_column(
        EnumText(ServiceState, length=32),
        nullable=False,
        default=ServiceState.SERVING,
        server_default=sa.text("'serving'"),
    )
    # self-config push pending (A 方案下发): set on every self-config-affecting change
    # (offline/online/bind/unbind/global config), cleared on node ack or register.
    config_dirty: Mapped[bool] = mapped_column(
        sa.Boolean,
        nullable=False,
        default=False,
        server_default=sa.text("0"),
    )
    # Admin placement switch (FR-4): false = leave the placement pool; existing
    # apps keep running.
    deployment_enabled: Mapped[bool] = mapped_column(
        sa.Boolean,
        nullable=False,
        default=True,
        server_default=sa.text("1"),
    )
    # Last register/bind time (observability only; heartbeat liveness is Redis, and
    # this column is deliberately never written on the 10s heartbeat).
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=naive_utc_now,
        server_default=func.current_timestamp(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=naive_utc_now,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class AgentAppInstance(DefaultFieldsMixin, Base):
    """Durable binding + lifecycle metadata for one App runtime role.

    An App may have one independently provisioned instance per ``runtime_role``.
    The container is disposable and rebuilt on demand, while ``local_data_path``
    remains the persisted source of truth for the role's files and transcripts.
    ``generation`` identifies the container generation used by conditional
    write-backs; the service layer owns incrementing and fencing semantics.
    """

    __tablename__ = "agent_app_instances"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="agent_app_instance_pkey"),
        sa.UniqueConstraint("app_id", "runtime_role", name="agent_app_instance_app_role_unique"),
        # Per-node / per-tenant scheduling and lookup.
        Index("agent_app_instance_tenant_node_idx", "tenant_id", "node_id"),
        # Role-scoped request resolution within a tenant.
        Index("agent_app_instance_tenant_app_role_status_idx", "tenant_id", "app_id", "runtime_role", "status"),
        # Maintenance scans over unavailable / deleting instances.
        Index("agent_app_instance_status_idx", "status"),
    )

    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    runtime_role: Mapped[RuntimeRole] = mapped_column(
        EnumText(RuntimeRole, length=32),
        nullable=False,
        default=RuntimeRole.PREVIEW,
        server_default=sa.text("'preview'"),
    )
    node_id: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[AppInstanceStatus] = mapped_column(
        EnumText(AppInstanceStatus, length=32),
        nullable=False,
        default=AppInstanceStatus.INITIALIZING,
        server_default=sa.text("'initializing'"),
    )
    generation: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=sa.text("0"),
        comment="Container generation, bumped on each rebuild to discard late write-backs from a superseded container.",
    )
    container_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    local_data_path: Mapped[str] = mapped_column(String(255), nullable=False)
    applied_config_source_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    applied_config_source_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    applied_config_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Terminal lifecycle fault observed from the node (e.g. a rejected lifecycle
    # body / runtime env). Non-null marks the row permanently unserviceable until
    # an explicit user action re-arms one attempt; retrying on its own cannot
    # succeed. Cleared by claim_generation (explicit rebuild) or a READY transition.
    fault_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AgentAppNodeBinding(Base):
    """App-level placement binding (agent-node-placement FR-1).

    Created synchronously in the app-creation transaction: one app occupies one
    slot on one node, shared by the preview and published instances (those rows
    are inserted asynchronously by the provisioning task and read this binding
    instead of scheduling). ``app_id`` is the primary key — the binding is
    unique per app and read-only after creation. Deleted when the app is
    deleted (``app_was_deleted``), releasing the node slot.
    """

    __tablename__ = "agent_app_node_bindings"
    __table_args__ = (
        sa.PrimaryKeyConstraint("app_id", name="agent_app_node_binding_pkey"),
        Index("agent_app_node_binding_node_idx", "node_id"),
        Index("agent_app_node_binding_tenant_idx", "tenant_id"),
    )

    app_id: Mapped[str] = mapped_column(StringUUID, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    node_id: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=naive_utc_now,
        server_default=func.current_timestamp(),
    )


class AgentWorkspaceBackupSnapshot(Base):
    """Cold-snapshot ledger (agent-workspace-backup 决策 D4, 2026-11-18).

    Authoritative metadata for Console-triggered node-level backups. The OSS object
    is the payload; this row is the durable, queryable record — it survives app
    unbind/delete and lets the snapshot list be served from the DB instead of a live
    OSS prefix listing. Only Console-initiated backups write here; the node's
    periodic sweep snapshots are not ledg book (they surface via OSS merge in the
    list path). ``snapshot_key`` is the logical key, unique per object.
    """

    __tablename__ = "agent_workspace_backup_snapshots"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="agent_workspace_backup_snapshot_pkey"),
        Index("agent_workspace_backup_snapshot_key_uq", "snapshot_key", unique=True),
        Index("agent_workspace_backup_snapshot_app_role_idx", "node_id", "app_id", "runtime_role", "taken_at"),
        Index("agent_workspace_backup_snapshot_node_taken_idx", "node_id", "taken_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    node_id: Mapped[str] = mapped_column(String(255), nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    runtime_role: Mapped[RuntimeRole] = mapped_column(
        EnumText(RuntimeRole, length=32),
        nullable=False,
        default=RuntimeRole.PREVIEW,
        server_default=sa.text("'preview'"),
    )
    snapshot_key: Mapped[str] = mapped_column(String(512), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=sa.text("0"))
    taken_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=naive_utc_now,
        server_default=func.current_timestamp(),
    )
