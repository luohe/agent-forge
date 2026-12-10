"""工作空间 Skill 包库与按 Agent 的绑定关系。

- ``SkillPackageVersion``：按 ``tenant_id`` 落库，sha256 幂等；任意 Agent 同步过的 ZIP 可复用。
- ``SkillBinding``：按 ``(tenant_id, agent_id, source_type, source_ref)``；绑定 / 解绑锚定当前 Agent。
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import DateTime, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import TypeBase
from .types import StringUUID


class SkillPackageSourceType(StrEnum):
    SKILLHUB = "skillhub"
    UPLOAD = "upload"


class SkillBindingStatus(StrEnum):
    BOUND = "bound"
    BINDING = "binding"
    FAILED = "failed"


class SkillPackageVersion(TypeBase):
    """租户级不可变 Skill 包版本。"""

    __tablename__ = "skill_package_versions"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="skill_package_versions_pkey"),
        # 同一 source 下同内容幂等；跨 source 允许各有一行并复用 storage_key。
        sa.UniqueConstraint(
            "tenant_id",
            "source_type",
            "source_ref",
            "sha256",
            name="uq_skill_package_versions_tenant_source_sha256",
        ),
        Index("idx_skill_package_versions_tenant_sha256", "tenant_id", "sha256"),
        Index(
            "idx_skill_package_versions_source",
            "tenant_id",
            "source_type",
            "source_ref",
            "source_version",
        ),
    )

    id: Mapped[str] = mapped_column(
        StringUUID, insert_default=lambda: str(uuid4()), default_factory=lambda: str(uuid4()), init=False
    )
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    size: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_version: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    skill_md_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    warnings: Mapped[list] = mapped_column(sa.JSON, nullable=False, default_factory=list)
    imported_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, insert_default=func.current_timestamp(), init=False
    )


class SkillBinding(TypeBase):
    """某个 Agent 对某个外部 Skill 的绑定关系。"""

    __tablename__ = "skill_bindings"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="skill_bindings_pkey"),
        sa.UniqueConstraint(
            "tenant_id",
            "agent_id",
            "source_type",
            "source_ref",
            name="uq_skill_bindings_agent_source",
        ),
        Index("idx_skill_bindings_agent", "tenant_id", "agent_id"),
    )

    id: Mapped[str] = mapped_column(
        StringUUID, insert_default=lambda: str(uuid4()), default_factory=lambda: str(uuid4()), init=False
    )
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    agent_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    remote_versions: Mapped[list] = mapped_column(sa.JSON, nullable=False, default_factory=list)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    author: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    description: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=SkillBindingStatus.BOUND.value
    )
    bound_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True, default=None)
    bound_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, insert_default=func.current_timestamp(), init=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        insert_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
        init=False,
    )
