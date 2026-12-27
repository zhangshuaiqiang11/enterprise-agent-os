"""Add structured evidence, Agentic RAG traces and participatory evaluation."""

import os

import sqlalchemy as sa
from alembic import op

revision = "d05080000003"
down_revision = "d05080000002"
branch_labels = depends_on = None


def upgrade():
    op.add_column(
        "knowledge_chunks", sa.Column("parent_chunk_id", sa.String(64), nullable=True), schema="iam"
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("element_type", sa.String(24), nullable=False, server_default="text"),
        schema="iam",
    )
    op.add_column(
        "knowledge_chunks",
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        schema="iam",
    )
    op.create_table(
        "knowledge_traces",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("route", sa.String(24), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("citations", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        schema="iam",
    )
    op.create_index(
        "ix_knowledge_traces_tenant_created", "knowledge_traces", ["tenant_id", "created_at"], schema="iam"
    )
    op.create_index(
        "ix_knowledge_traces_actor_created", "knowledge_traces", ["user_id", "created_at"], schema="iam"
    )
    op.create_table(
        "knowledge_evaluation_cases",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("expected_answer", sa.Text(), nullable=True),
        sa.Column("expected_file_ids", sa.JSON(), nullable=False),
        sa.Column("must_abstain", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("review_label", sa.String(32), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewer_id", sa.String(64), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("round_no BETWEEN 1 AND 4", name="ck_knowledge_eval_round"),
        sa.CheckConstraint(
            "review_label IS NULL OR review_label IN ('correct','missed_evidence','wrong_route','bad_citation','permission','should_abstain','other')",
            name="ck_knowledge_eval_label",
        ),
        schema="iam",
    )
    op.create_index(
        "ix_knowledge_eval_case_tenant_round", "knowledge_evaluation_cases", ["tenant_id", "round_no"], schema="iam"
    )
    op.create_table(
        "knowledge_evaluation_runs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("round_no", sa.Integer(), nullable=False),
        sa.Column("dataset_version", sa.String(64), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("round_no BETWEEN 1 AND 4", name="ck_knowledge_eval_run_round"),
        schema="iam",
    )
    op.create_index(
        "ix_knowledge_eval_run_tenant_created", "knowledge_evaluation_runs", ["tenant_id", "created_at"], schema="iam"
    )
    role = op.get_bind().dialect.identifier_preparer.quote(os.environ["PLATFORM_DB_USER"])
    op.execute(f"GRANT SELECT, INSERT ON iam.knowledge_traces TO {role}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON iam.knowledge_evaluation_cases TO {role}")
    op.execute(f"GRANT SELECT, INSERT ON iam.knowledge_evaluation_runs TO {role}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA iam TO {role}")


def downgrade():
    op.drop_index("ix_knowledge_eval_run_tenant_created", table_name="knowledge_evaluation_runs", schema="iam")
    op.drop_table("knowledge_evaluation_runs", schema="iam")
    op.drop_index("ix_knowledge_eval_case_tenant_round", table_name="knowledge_evaluation_cases", schema="iam")
    op.drop_table("knowledge_evaluation_cases", schema="iam")
    op.drop_index("ix_knowledge_traces_actor_created", table_name="knowledge_traces", schema="iam")
    op.drop_index("ix_knowledge_traces_tenant_created", table_name="knowledge_traces", schema="iam")
    op.drop_table("knowledge_traces", schema="iam")
    op.drop_column("knowledge_chunks", "metadata_json", schema="iam")
    op.drop_column("knowledge_chunks", "element_type", schema="iam")
    op.drop_column("knowledge_chunks", "parent_chunk_id", schema="iam")
