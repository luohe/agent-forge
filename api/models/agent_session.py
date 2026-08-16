from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, DefaultFieldsMixin
from .types import EnumText, StringUUID


class SessionStatus(StrEnum):
    IDLE = "idle"
    ACTIVE = "active"
    INTERRUPTING = "interrupting"
    UNAVAILABLE = "unavailable"
    CLOSED = "closed"


class OwnerType(StrEnum):
    ACCOUNT = "account"
    END_USER = "end_user"


class AgentSession(DefaultFieldsMixin, Base):
    """Persistent metadata for one Agent SDK session.

    Conversation content remains in the shared SDK SessionStore.
    """

    __tablename__ = "agent_sessions"
    __table_args__ = (
        Index(
            "agent_session_tenant_owner_agent_app_idx",
            "tenant_id",
            "owner_type",
            "owner_id",
            "agent_id",
            "app_id",
            "deleted_at",
        ),
        Index("agent_session_owner_heartbeat_idx", "status", "owner_heartbeat_at"),
        Index("agent_session_sdk_session_id_unique", "sdk_session_id", unique=True),
    )

    sdk_session_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    owner_type: Mapped[OwnerType] = mapped_column(EnumText(OwnerType, length=32), nullable=False)
    owner_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    agent_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    storage_prefix: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[SessionStatus] = mapped_column(
        EnumText(SessionStatus, length=32),
        nullable=False,
        default=SessionStatus.IDLE.value,
        server_default=SessionStatus.IDLE.value,
    )
    runtime_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    owner_generation: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    owner_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    input_cursor: Mapped[str] = mapped_column(String(255), nullable=False, default="0-0", server_default="0-0")
    last_input_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    last_output_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    current_model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_config_snapshot_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    last_error_category: Mapped[str | None] = mapped_column(String(255), nullable=True)
    diagnostic_code: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
