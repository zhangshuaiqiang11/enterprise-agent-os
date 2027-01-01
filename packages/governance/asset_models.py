"""Versioned, tenant-owned composed agents and content-free run receipts."""
from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column
from packages.database.session import Base


class AgentAsset(Base):
    __tablename__ = "agent_assets"
    agent_id: Mapped[str] = mapped_column(ForeignKey("iam.agents.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)
    owner_id: Mapped[str] = mapped_column(String(64))
    latest: Mapped[int] = mapped_column(default=1)
    revision: Mapped[int] = mapped_column(default=1)


class AgentRelease(Base):
    __tablename__ = "agent_releases"
    agent_id: Mapped[str] = mapped_column(ForeignKey("iam.agent_assets.agent_id"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    definition: Mapped[dict] = mapped_column(JSON)
    author: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    tested: Mapped[bool] = mapped_column(default=False)
    published: Mapped[bool] = mapped_column(default=False)


class AgentReceipt(Base):
    __tablename__ = "agent_receipts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    agent_id: Mapped[str] = mapped_column(String(100), index=True)
    version: Mapped[int]
    mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20))
    metrics: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
