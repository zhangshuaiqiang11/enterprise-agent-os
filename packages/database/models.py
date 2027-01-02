from datetime import datetime
from sqlalchemy import BigInteger, Float, Integer, CheckConstraint, Index, JSON

from sqlalchemy import (
    String,
    Boolean,
    ForeignKey,
    DateTime,
    func,
    true,
    Text,
)

from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import (
    CheckConstraint,
    Integer,
    UniqueConstraint,
    text,
)
from packages.database.session import Base


# 1. 租户表
class Tenant(Base):

    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    name: Mapped[str] = mapped_column(String(128), nullable=False)

    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())


# 2. 用户表
class User(Base):

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    username: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)

    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)

    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)

    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())

    knowledge_clearance: Mapped[int] = mapped_column(Integer, server_default=text("1"), default=1)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# 3. 角色表
class Role(Base):

    __tablename__ = "roles"

    code: Mapped[str] = mapped_column(String(64), primary_key=True)

    name: Mapped[str] = mapped_column(String(128))


# 4. 权限表
class Permission(Base):

    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(String(128), primary_key=True)

    name: Mapped[str] = mapped_column(String(128))


# 5. 用户角色关联表
class UserRole(Base):

    __tablename__ = "user_roles"

    user_id: Mapped[str] = mapped_column(
        ForeignKey("iam.users.id", ondelete="CASCADE"), primary_key=True
    )

    role_code: Mapped[str] = mapped_column(
        ForeignKey("iam.roles.code"), primary_key=True
    )


# 6. 角色权限关联表
class RolePermission(Base):

    __tablename__ = "role_permissions"

    role_code: Mapped[str] = mapped_column(
        ForeignKey("iam.roles.code", ondelete="CASCADE"), primary_key=True
    )

    permission_code: Mapped[str] = mapped_column(
        ForeignKey("iam.permissions.code"), primary_key=True
    )


# 7. 审批任务表
class ReviewTask(Base):

    __tablename__ = "review_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)

    title: Mapped[str] = mapped_column(String(255))


# 8. 报价业务资源表
class Quote(Base):

    __tablename__ = "quotes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)

    title: Mapped[str] = mapped_column(String(255))

    price_cents: Mapped[int] = mapped_column(Integer)

    cost_cents: Mapped[int] = mapped_column(Integer)

    status: Mapped[str] = mapped_column(String(32))

    __table_args__ = (
        CheckConstraint("price_cents >= 0 AND cost_cents >= 0", name="ck_quote_amount"),
        CheckConstraint("status IN ('published', 'archived')", name="ck_quote_status"),
    )


# 9. 报价资源 ACL 授权表
class QuoteGrant(Base):

    __tablename__ = "quote_grants"

    quote_id: Mapped[str] = mapped_column(
        ForeignKey("iam.quotes.id", ondelete="CASCADE"), primary_key=True
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey("iam.users.id", ondelete="CASCADE"), primary_key=True
    )

    action: Mapped[str] = mapped_column(
        ForeignKey("iam.permissions.code"), primary_key=True
    )


# 9.1 部门业务单 ACL 授权表。角色有 dept:run 还不够，必须写进这张单的名单。
class DepartmentCaseGrant(Base):

    __tablename__ = "department_case_grants"
    __table_args__ = (Index("ix_iam_department_case_grants_user_id", "user_id"),)

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("iam.tenants.id"), primary_key=True
    )

    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)

    case_id: Mapped[str] = mapped_column(String(64), primary_key=True)

    user_id: Mapped[str] = mapped_column(
        ForeignKey("iam.users.id", ondelete="CASCADE"), primary_key=True
    )

    action: Mapped[str] = mapped_column(
        ForeignKey("iam.permissions.code"), primary_key=True
    )


class Agent(Base):

    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint(
            "canary_percent >= 0 " "AND canary_percent <= 100",
            name="ck_agents_canary_percent",
        ),
        CheckConstraint(
            "canary_percent = 0 OR "
            "(candidate_version IS NOT NULL "
            "AND candidate_version <> version)",
            name="ck_agents_canary_version",
        ),
    )

    candidate_version: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

    canary_percent: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    id: Mapped[str] = mapped_column(
        String(100),
        primary_key=True,
    )

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    protocol: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    capability: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
    )

    binding: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    version: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )


class TenantAgent(Base):

    __tablename__ = "tenant_agents"

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("iam.tenants.id"),
        primary_key=True,
    )

    agent_id: Mapped[str] = mapped_column(
        ForeignKey("iam.agents.id"),
        primary_key=True,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
    )


class StudioRun(Base):

    __tablename__ = "studio_runs"

    id: Mapped[str] = mapped_column(
        String(32),
        primary_key=True,
    )

    tenant: Mapped[str] = mapped_column(
        String(64),
        index=True,
    )

    owner: Mapped[str] = mapped_column(
        String(64),
    )

    thread: Mapped[str | None] = mapped_column(
        String(128),
        index=True,
    )

    updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        index=True,
    )

    doc: Mapped[dict] = mapped_column(
        JSON,
    )


class ModelUsageEvent(Base):
    """Minimal model/response timing record scoped to a persisted chat run."""

    __tablename__ = "model_usage_events"
    __table_args__ = (
        CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="ck_model_usage_input_tokens"),
        CheckConstraint("output_tokens IS NULL OR output_tokens >= 0", name="ck_model_usage_output_tokens"),
        CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name="ck_model_usage_total_tokens"),
        CheckConstraint("cost_micro_usd IS NULL OR cost_micro_usd >= 0", name="ck_model_usage_cost"),
        Index("ix_iam_model_usage_tenant_created", "tenant_id", "created_at"),
        Index("ix_iam_model_usage_tenant_conversation", "tenant_id", "conversation_id", "created_at"),
        Index("ix_iam_model_usage_tenant_stage_created", "tenant_id", "stage", "created_at"),
    )

    call_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("iam.studio_runs.id", ondelete="CASCADE"), nullable=False
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_micro_usd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cost_basis: Mapped[str] = mapped_column(String(32), nullable=False)
    elapsed_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ttft_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    e2e_first_token_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    tpot_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# =====================================================
# Agent 独立偏好记忆
# =====================================================


class AgentPreference(Base):

    __tablename__ = "agent_preference"

    tenant: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
    )

    owner: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
    )

    live: Mapped[bool] = mapped_column(
        Boolean,
        primary_key=True,
    )

    role: Mapped[str] = mapped_column(
        String(16),
        primary_key=True,
    )

    agent: Mapped[str] = mapped_column(
        String(32),
        primary_key=True,
    )

    choice: Mapped[str] = mapped_column(
        String(24),
    )

    expires: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
    )


# =====================================================
# Day05-03 统一文件资产、版本、ACL 与任务绑定
# =====================================================


class AssetFile(Base):

    __tablename__ = "asset_files"

    __table_args__ = (
        CheckConstraint(
            "media_kind IN ('text', 'document', 'image', 'audio')",
            name="ck_asset_files_media_kind",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_asset_files_status",
        ),
        CheckConstraint(
            "current_version >= 1",
            name="ck_asset_files_version",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    tenant_id: Mapped[str] = mapped_column(
        ForeignKey("iam.tenants.id"),
        index=True,
    )

    project_id: Mapped[str] = mapped_column(
        String(64),
        index=True,
    )

    owner_id: Mapped[str] = mapped_column(
        ForeignKey("iam.users.id"),
        index=True,
    )

    filename: Mapped[str] = mapped_column(String(255), nullable=False)

    media_kind: Mapped[str] = mapped_column(String(16), nullable=False)

    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)

    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        server_default=text("'draft'"),
    )

    current_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class AssetFileVersion(Base):

    __tablename__ = "asset_file_versions"

    __table_args__ = (
        UniqueConstraint(
            "file_id",
            "version",
            name="uq_asset_file_versions_file_version",
        ),
        CheckConstraint(
            "version >= 1 AND size_bytes >= 0",
            name="ck_asset_file_versions_size",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    file_id: Mapped[str] = mapped_column(
        ForeignKey("iam.asset_files.id", ondelete="CASCADE"),
        index=True,
    )

    tenant_id: Mapped[str] = mapped_column(String(64), index=True)

    version: Mapped[int] = mapped_column(Integer, nullable=False)

    bucket: Mapped[str] = mapped_column(String(128), nullable=False)

    object_key: Mapped[str] = mapped_column(
        String(512),
        unique=True,
        nullable=False,
    )

    etag: Mapped[str | None] = mapped_column(String(128), nullable=True)

    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    sha256: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)

    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False)

    uploaded_by: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class CodingAppRun(Base):
    """An isolated preview instance bound to one owner's immutable source version."""

    __tablename__ = "coding_app_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('building','starting','running','failed','stopped','expired')",
            name="ck_coding_app_runs_status",
        ),
        CheckConstraint("source_version >= 1", name="ck_coding_app_runs_source_version"),
        CheckConstraint(
            "bundle_version IS NULL OR bundle_version >= 1",
            name="ck_coding_app_runs_bundle_version",
        ),
        Index("ix_iam_coding_app_runs_tenant_owner_created", "tenant_id", "owner_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), nullable=False)
    owner_id: Mapped[str] = mapped_column(ForeignKey("iam.users.id"), nullable=False)
    source_file_id: Mapped[str] = mapped_column(
        ForeignKey("iam.asset_files.id", ondelete="RESTRICT"), nullable=False
    )
    source_version: Mapped[int] = mapped_column(Integer, nullable=False)
    bundle_file_id: Mapped[str | None] = mapped_column(
        ForeignKey("iam.asset_files.id", ondelete="RESTRICT"), nullable=True
    )
    bundle_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sandbox_id: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AssetFileGrant(Base):

    __tablename__ = "asset_file_grants"

    file_id: Mapped[str] = mapped_column(
        ForeignKey("iam.asset_files.id", ondelete="CASCADE"),
        primary_key=True,
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey("iam.users.id", ondelete="CASCADE"),
        primary_key=True,
    )

    action: Mapped[str] = mapped_column(String(64), primary_key=True)

    granted_by: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class TaskFileBinding(Base):

    __tablename__ = "task_file_bindings"

    __table_args__ = (
        CheckConstraint(
            "pinned_version >= 1",
            name="ck_task_file_bindings_version",
        ),
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)

    file_id: Mapped[str] = mapped_column(
        ForeignKey("iam.asset_files.id", ondelete="CASCADE"),
        primary_key=True,
    )

    tenant_id: Mapped[str] = mapped_column(String(64), index=True)

    project_id: Mapped[str] = mapped_column(String(64), nullable=False)

    owner_id: Mapped[str] = mapped_column(String(64), nullable=False)

    pinned_version: Mapped[int] = mapped_column(Integer, nullable=False)

    agent_chain: Mapped[list] = mapped_column(JSON, nullable=False)

    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class IamAuditLog(Base):

    __tablename__ = "iam_audit_logs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True)

    actor_user_id: Mapped[str] = mapped_column(String(64), index=True)

    action: Mapped[str] = mapped_column(String(64), nullable=False)

    target_type: Mapped[str] = mapped_column(String(32), nullable=False)

    target_id: Mapped[str] = mapped_column(String(128), nullable=False)

    detail: Mapped[dict] = mapped_column(JSON, nullable=False)

    request_id: Mapped[str] = mapped_column(String(64), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class AuditAttempt(Base):
    """一次不可变的任务身份。wake_at 同时调度投递与对账。"""

    __tablename__ = "audit_attempts"
    __table_args__ = (
        UniqueConstraint("run_id", "number", name="uq_audit_round"),
        CheckConstraint("number >= 1", name="ck_audit_round"),
        Index("ix_attempts_due", "namespace", "wake_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("iam.studio_runs.id", ondelete="CASCADE")
    )
    namespace: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    retry_of: Mapped[str | None] = mapped_column(String(32))
    number: Mapped[int] = mapped_column(Integer)
    bindings: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(String(80))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    wake_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sandbox_phase: Mapped[str] = mapped_column(String(16))
    sandbox_id: Mapped[str | None] = mapped_column(String(128))
    watch_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict | None] = mapped_column(JSON)


# Agent Run 运行档案表（Day05/06）
class AgentRun(Base):

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    agent_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, server_default=text("'pending'")
    )

    # 幂等键：同一租户同一 key 只允许一个 Run，重复提交返回已有记录
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)

    celery_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    input_payload: Mapped[dict] = mapped_column(
        JSON, nullable=False, server_default=text("'{}'")
    )

    output_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_agent_runs_tenant_idempotency"
        ),
        CheckConstraint(
            "status IN ('pending','running','waiting_approval','succeeded','failed','cancelled')",
            name="ck_agent_runs_status",
        ),
    )


# 文件元数据表（Day05/07）：本体在对象存储，这里只记档案
class FileRecord(Base):

    __tablename__ = "file_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    tenant_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)

    filename: Mapped[str] = mapped_column(String(255), nullable=False)

    # 对象存储里的 key，带租户前缀做隔离
    object_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)

    content_type: Mapped[str] = mapped_column(String(128), nullable=False)

    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    # 生命周期：uploaded -> scanning -> ready -> archived / deleted
    status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, server_default=text("'uploaded'")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('uploaded','scanning','ready','archived','deleted')",
            name="ck_file_records_status",
        ),
    )


class ManagedAgent(Base):
    __tablename__ = "managed_agents"
    agent_id: Mapped[str] = mapped_column(ForeignKey("iam.agents.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), index=True)
    template_id: Mapped[str] = mapped_column(String(100))


class NavigationPreference(Base):
    __tablename__ = "navigation_preferences"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), primary_key=True)
    settings: Mapped[dict] = mapped_column(JSON, nullable=False)


class TenantRolePermissionOverride(Base):
    """A tenant's explicit grant or denial over the shared role baseline."""
    __tablename__ = "tenant_role_permission_overrides"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), primary_key=True)
    role_code: Mapped[str] = mapped_column(ForeignKey("iam.roles.code"), primary_key=True)
    permission_code: Mapped[str] = mapped_column(ForeignKey("iam.permissions.code"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)


class SandboxInstance(Base):
    """Platform ledger for one OpenSandbox instance."""

    __tablename__ = "sandbox_instances"
    __table_args__ = (
        UniqueConstraint("sandbox_id", name="uq_iam_sandbox_instances_sandbox"),
        CheckConstraint(
            "kind IN ('audit','coding_build','coding_preview','debug')",
            name="ck_sandbox_instances_kind",
        ),
        CheckConstraint(
            "status IN ('pending','running','paused','stopping','terminated','failed','expired','unknown')",
            name="ck_sandbox_instances_status",
        ),
        Index("ix_iam_sandbox_instances_tenant_owner_created", "tenant_id", "owner_id", "created_at"),
        Index("ix_iam_sandbox_instances_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sandbox_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id"), nullable=False)
    owner_id: Mapped[str] = mapped_column(ForeignKey("iam.users.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    image: Mapped[str | None] = mapped_column(String(256), nullable=True)
    cpu: Mapped[str | None] = mapped_column(String(16), nullable=True)
    memory: Mapped[str | None] = mapped_column(String(16), nullable=True)
    ttl_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    live_state: Mapped[str | None] = mapped_column(String(24), nullable=True)
    orphan: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    note: Mapped[str | None] = mapped_column(String(256), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, server_default=text("'{}'::json"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    destroyed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class SandboxGrant(Base):
    __tablename__ = "sandbox_grants"

    instance_id: Mapped[str] = mapped_column(
        ForeignKey("iam.sandbox_instances.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("iam.users.id", ondelete="CASCADE"), primary_key=True)
    action: Mapped[str] = mapped_column(ForeignKey("iam.permissions.code"), primary_key=True)
    granted_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SandboxPolicy(Base):
    __tablename__ = "sandbox_policies"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id", ondelete="CASCADE"), primary_key=True)
    audit_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="300")
    build_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="420")
    preview_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="600")
    debug_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="600")
    max_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="600")
    user_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, server_default="3")
    tenant_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, server_default="12")
    auto_reclaim: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    secret_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="600")
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SandboxTemplate(Base):
    __tablename__ = "sandbox_templates"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_iam_sandbox_templates_tenant_name"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    image: Mapped[str] = mapped_column(String(256), nullable=False)
    cpu: Mapped[str] = mapped_column(String(16), nullable=False, server_default="1")
    memory: Mapped[str] = mapped_column(String(16), nullable=False, server_default="512Mi")
    ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="600")
    network_default: Mapped[str] = mapped_column(String(8), nullable=False, server_default="deny")
    entrypoint: Mapped[list] = mapped_column(JSON, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    created_by: Mapped[str] = mapped_column(ForeignKey("iam.users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SandboxSecret(Base):
    """Secret metadata only. Plaintext never lands in this table."""

    __tablename__ = "sandbox_secrets"
    __table_args__ = (
        UniqueConstraint("instance_id", "name", name="uq_iam_sandbox_secrets_instance_name"),
        CheckConstraint("status IN ('active','expired','revoked')", name="ck_sandbox_secrets_status"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey("iam.sandbox_instances.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("iam.users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QuotaLimit(Base):
    """后台可改的请求配额。空字段表示沿用上一层默认值。"""

    __tablename__ = "quota_limits"
    __table_args__ = (
        CheckConstraint("scope IN ('global','tenant','user')", name="ck_quota_limits_scope"),
        CheckConstraint(
            "(scope = 'global' AND tenant_id IS NULL AND user_id IS NULL) OR "
            "(scope = 'tenant' AND tenant_id IS NOT NULL AND user_id IS NULL) OR "
            "(scope = 'user' AND tenant_id IS NOT NULL AND user_id IS NOT NULL)",
            name="ck_quota_limits_scope_keys",
        ),
        Index(
            "uq_iam_quota_limits_global",
            "scope",
            unique=True,
            postgresql_where=text("scope = 'global'"),
        ),
        Index(
            "uq_iam_quota_limits_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=text("scope = 'tenant'"),
        ),
        Index(
            "uq_iam_quota_limits_user",
            "tenant_id",
            "user_id",
            unique=True,
            postgresql_where=text("scope = 'user'"),
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    tenant_id: Mapped[str | None] = mapped_column(ForeignKey("iam.tenants.id", ondelete="CASCADE"), nullable=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("iam.users.id", ondelete="CASCADE"), nullable=True)
    studio_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    studio_daily: Mapped[int | None] = mapped_column(Integer, nullable=True)
    search_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gateway_rpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gateway_daily_micro_usd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    request_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SandboxEvent(Base):
    __tablename__ = "sandbox_events"
    __table_args__ = (
        CheckConstraint("result IN ('allow','deny','error')", name="ck_sandbox_events_result"),
        Index("ix_iam_sandbox_events_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("iam.tenants.id", ondelete="CASCADE"), nullable=False)
    instance_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False, server_default=text("'{}'::json"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
