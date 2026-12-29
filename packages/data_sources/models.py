"""Tenant-scoped, metadata-only data source catalog."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from packages.database.session import Base


class DataSource(Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_source_tenant_id"),
        UniqueConstraint("tenant_id", "name", name="uq_source_tenant_name"),
        UniqueConstraint("tenant_id", "kind", "connection_ref", name="uq_source_connector"),
        CheckConstraint("kind IN ('postgresql','minio','sqlite')", name="ck_source_kind"),
        CheckConstraint(
            "status IN ('registered','connected','ready','failed')", name="ck_source_status"
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"))
    owner_id: Mapped[str] = mapped_column(ForeignKey("iam.users.id"))
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))
    connection_ref: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="registered")
    schema_snapshot: Mapped[list[dict]] = mapped_column(JSON, default=list)


class DataSourceGrant(Base):
    __tablename__ = "data_source_grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["iam.data_sources.tenant_id", "iam.data_sources.id"],
            ondelete="CASCADE",
        ),
    )

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("iam.users.id", ondelete="CASCADE"), primary_key=True
    )


class DataSourceEvent(Base):
    """Append-only operational evidence for data-source actions."""

    __tablename__ = "data_source_events"
    __table_args__ = (
        CheckConstraint(
            "action IN ('register','test','discover','grant','revoke')",
            name="ck_data_source_event_action",
        ),
        CheckConstraint("status IN ('success','failed')", name="ck_data_source_event_status"),
        CheckConstraint("duration_ms >= 0", name="ck_data_source_event_duration"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    source_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    duration_ms: Mapped[int] = mapped_column(nullable=False)
    table_count: Mapped[int] = mapped_column(nullable=False, default=0)
    column_count: Mapped[int] = mapped_column(nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class QueryEvent(Base):
    """Record the decision without retaining user questions, bound values or result rows."""

    __tablename__ = "query_events"
    __table_args__ = (Index("ix_query_events_tenant_time", "tenant_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(48))
    metrics: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
