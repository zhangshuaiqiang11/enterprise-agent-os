"""Private knowledge bases. A revision is also a durable indexing job."""
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from packages.database.session import Base


def now():
    return datetime.now(UTC)


def uid():
    return uuid4().hex


class Record:
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Library(Record, Base):
    __tablename__ = "kb_libraries"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("iam.users.id"))
    name: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(128))
    vector_store: Mapped[str] = mapped_column(String(20), default="postgres", server_default="postgres")
    vector_config: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    classification: Mapped[int] = mapped_column(default=1, server_default="1")
    allowed_departments: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    allow_external: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    rules: Mapped[list] = mapped_column(JSON, default=list)
    revision: Mapped[int] = mapped_column(default=1)
    removed: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Department(Record, Base):
    __tablename__ = "kb_departments"
    __table_args__ = (UniqueConstraint("tenant_id", "name"),)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"))
    name: Mapped[str] = mapped_column(String(80))
    members: Mapped[list] = mapped_column(JSON)


class Document(Record, Base):
    __tablename__ = "kb_documents"
    library_id: Mapped[str] = mapped_column(ForeignKey("iam.kb_libraries.id"), index=True)
    active: Mapped[int | None]
    latest: Mapped[int] = mapped_column(default=0)
    removed: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Revision(Record, Base):
    __tablename__ = "kb_revisions"
    __table_args__ = (
        UniqueConstraint("document_id", "version"),
        ForeignKeyConstraint(["asset_file_id", "asset_version"],
                             ["iam.asset_file_versions.file_id", "iam.asset_file_versions.version"],
                             name="fk_kb_revision_asset_version"),
        Index("ix_kb_jobs", "status", "created_at"),
    )
    document_id: Mapped[str] = mapped_column(ForeignKey("iam.kb_documents.id"))
    version: Mapped[int]
    asset_file_id: Mapped[str] = mapped_column(String(64))
    asset_version: Mapped[int]
    parent: Mapped[int | None]
    author: Mapped[str]
    filename: Mapped[str]
    object_key: Mapped[str]
    mime: Mapped[str]
    digest: Mapped[str]
    config: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str]
    edits: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(default="queued")
    steps: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(default="")
    count: Mapped[int] = mapped_column(default=0)
    lease: Mapped[str | None]
    expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0)


class Passage(Record, Base):
    __tablename__ = "kb_passages"
    __table_args__ = (UniqueConstraint("revision_id", "position"),)
    revision_id: Mapped[str] = mapped_column(ForeignKey("iam.kb_revisions.id"))
    position: Mapped[int]
    page: Mapped[int]
    original: Mapped[str]
    text: Mapped[str]
    context: Mapped[str | None] = mapped_column(Text)
    vector: Mapped[list] = mapped_column(JSON)


class Event(Record, Base):
    __tablename__ = "kb_events"
    library_id: Mapped[str] = mapped_column(ForeignKey("iam.kb_libraries.id"), index=True)
    actor: Mapped[str]
    action: Mapped[str]
    details: Mapped[dict] = mapped_column(JSON)
