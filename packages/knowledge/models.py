from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from packages.database.session import Base


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "source_id"],
            ["iam.data_sources.tenant_id", "iam.data_sources.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("tenant_id", "source_id", "file_id", "position", name="uq_kb_position"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[str] = mapped_column(String(64))
    file_id: Mapped[str] = mapped_column(ForeignKey("iam.asset_files.id", ondelete="CASCADE"))
    version: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    page: Mapped[int]
    position: Mapped[int]
    parent_chunk_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    element_type: Mapped[str] = mapped_column(String(24), default="text", nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    start: Mapped[int]
    end: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(128))
    embedding: Mapped[list[float]] = mapped_column(JSON)


class KnowledgeTrace(Base):
    __tablename__ = "knowledge_traces"
    __table_args__ = (
        Index("ix_knowledge_traces_tenant_created", "tenant_id", "created_at"),
        Index("ix_knowledge_traces_actor_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[str] = mapped_column(String(24), nullable=False)
    plan: Mapped[dict] = mapped_column(JSON, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list] = mapped_column(JSON, nullable=False)
    metrics: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class KnowledgeEvaluationCase(Base):
    __tablename__ = "knowledge_evaluation_cases"
    __table_args__ = (
        Index("ix_knowledge_eval_case_tenant_round", "tenant_id", "round_no"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    expected_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_file_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    expected_versions: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    must_abstain: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    review_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class KnowledgeEvaluationRun(Base):
    __tablename__ = "knowledge_evaluation_runs"
    __table_args__ = (Index("ix_knowledge_eval_run_tenant_created", "tenant_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, nullable=False)
    dataset_version: Mapped[str] = mapped_column(String(64), nullable=False)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False)
    report: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class KnowledgeReview(Base):
    """Human decisions are separate from the immutable machine report."""
    __tablename__ = "knowledge_reviews"

    run_id: Mapped[str] = mapped_column(ForeignKey("iam.knowledge_evaluation_runs.id"), primary_key=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("iam.knowledge_evaluation_cases.id"), primary_key=True)
    label: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
