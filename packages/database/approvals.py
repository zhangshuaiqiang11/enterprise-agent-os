"""ORM mapping of the approval table already created in migration d05040000001."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from packages.database.session import Base


class ExecutionApproval(Base):
    __tablename__ = "execution_approvals"
    __table_args__ = (
        CheckConstraint(
            "risk_level IN ('low','medium','high','critical')", name="ck_execution_approvals_risk"
        ),
        CheckConstraint(
            "status IN ('pending','approved','rejected','deferred','blocked','completed')",
            name="ck_execution_approvals_status",
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str | None] = mapped_column(String(64), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)
    requester_id: Mapped[str] = mapped_column(ForeignKey("iam.users.id"), index=True)
    reviewer_id: Mapped[str | None] = mapped_column(ForeignKey("iam.users.id"))
    action: Mapped[str] = mapped_column(String(64))
    target_resource: Mapped[str] = mapped_column(String(255))
    file_id: Mapped[str | None] = mapped_column(
        ForeignKey("iam.asset_files.id", ondelete="SET NULL")
    )
    pinned_version: Mapped[int | None]
    agent_chain: Mapped[list[str]] = mapped_column(JSON)
    required_permissions: Mapped[list[str]] = mapped_column(JSON)
    payload_json: Mapped[dict] = mapped_column(JSON)
    payload_digest: Mapped[str] = mapped_column(String(64))
    risk_level: Mapped[str] = mapped_column(String(16))
    require_independent_reviewer: Mapped[bool] = mapped_column(Boolean, server_default=true())
    summary: Mapped[str] = mapped_column(String(500), server_default=text("''"))
    status: Mapped[str] = mapped_column(String(24), server_default=text("'pending'"))
    decision_reason: Mapped[str | None] = mapped_column(String(64))
    decision_comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
