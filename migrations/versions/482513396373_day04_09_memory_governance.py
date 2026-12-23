"""day04_09_memory_governance

Revision ID: 482513396373
Revises: 2ec985e4a4ac
Create Date: 2026-12-23 21:39:53.803050

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "482513396373"
down_revision: Union[str, Sequence[str], None] = "2ec985e4a4ac"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade():

    op.execute("""
    ALTER TABLE agent_memory_records

    ADD COLUMN source_type VARCHAR(64)
        NOT NULL DEFAULT 'agent_generated',

    ADD COLUMN source_ref TEXT,

    ADD COLUMN evidence JSONB
        NOT NULL DEFAULT '[]'::jsonb,

    ADD COLUMN confidence NUMERIC(4,3)
        NOT NULL DEFAULT 0.500
        CHECK (confidence BETWEEN 0 AND 1),

    ADD COLUMN authority_rank SMALLINT
        NOT NULL DEFAULT 0
        CHECK (authority_rank BETWEEN 0 AND 100),

    ADD COLUMN last_verified_at TIMESTAMPTZ;
    """)

    op.execute("""
    CREATE TABLE agent_memory_authority_policies (

        policy_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

        tenant_id VARCHAR(128) NOT NULL,

        namespace VARCHAR(128) NOT NULL,

        allowed_agent_id VARCHAR(128) NOT NULL,

        source_type VARCHAR(64) NOT NULL,

        authority_rank SMALLINT NOT NULL
            CHECK (authority_rank BETWEEN 0 AND 100),

        auto_approve BOOLEAN NOT NULL DEFAULT FALSE,

        auto_promote_higher BOOLEAN NOT NULL DEFAULT FALSE,

        requires_evidence BOOLEAN NOT NULL DEFAULT TRUE,

        min_confidence NUMERIC(4,3) NOT NULL DEFAULT 0.800
            CHECK (min_confidence BETWEEN 0 AND 1),

        enabled BOOLEAN NOT NULL DEFAULT TRUE,

        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        CONSTRAINT uq_memory_authority_policy
        UNIQUE (
            tenant_id,
            namespace,
            allowed_agent_id,
            source_type
        )
    );
    """)

    op.execute("""
    CREATE INDEX ix_memory_authority_lookup
    ON agent_memory_authority_policies (
        tenant_id,
        namespace,
        allowed_agent_id,
        enabled
    );
    """)

    op.execute("""
    CREATE TABLE agent_memory_candidates (

        candidate_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

        tenant_id VARCHAR(128) NOT NULL,

        scope VARCHAR(16) NOT NULL
            CHECK (scope IN ('private', 'shared')),

        owner_agent_id VARCHAR(128),

        namespace VARCHAR(128) NOT NULL,

        memory_key VARCHAR(256) NOT NULL,

        value JSONB NOT NULL,

        source_agent_id VARCHAR(128) NOT NULL,

        source_type VARCHAR(64) NOT NULL,

        source_ref TEXT,

        evidence JSONB NOT NULL DEFAULT '[]'::jsonb,

        confidence NUMERIC(4,3) NOT NULL
            CHECK (confidence BETWEEN 0 AND 1),

        authority_rank SMALLINT NOT NULL,

        priority SMALLINT NOT NULL DEFAULT 50,

        sensitivity VARCHAR(24) NOT NULL DEFAULT 'internal',

        expires_at TIMESTAMPTZ,

        status VARCHAR(24) NOT NULL DEFAULT 'pending_review'
            CHECK (
                status IN (
                    'pending_review',
                    'approved',
                    'rejected',
                    'corroborated'
                )
            ),

        source_trace_id VARCHAR(128),

        source_task_id VARCHAR(128),

        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        CONSTRAINT ck_candidate_owner
        CHECK (
            (scope = 'private' AND owner_agent_id IS NOT NULL)
            OR
            (scope = 'shared' AND owner_agent_id IS NULL)
        )
    );
    """)

    op.execute("""
    CREATE INDEX ix_memory_candidates_lookup
    ON agent_memory_candidates (
        tenant_id,
        namespace,
        memory_key,
        status,
        created_at DESC
    );
    """)

    op.execute("""
    CREATE TABLE agent_memory_conflicts (

        conflict_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

        tenant_id VARCHAR(128) NOT NULL,

        current_memory_id UUID NOT NULL
            REFERENCES agent_memory_records(id),

        candidate_id UUID NOT NULL
            REFERENCES agent_memory_candidates(candidate_id),

        status VARCHAR(16) NOT NULL DEFAULT 'open'
            CHECK (
                status IN (
                    'open',
                    'resolved',
                    'rejected'
                )
            ),

        resolution_strategy VARCHAR(32),

        winner_memory_id UUID
            REFERENCES agent_memory_records(id),

        resolved_by VARCHAR(128),

        resolution_reason TEXT,

        trace_id VARCHAR(128),

        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        resolved_at TIMESTAMPTZ
    );
    """)

    op.execute("""
    CREATE UNIQUE INDEX uq_memory_open_candidate_conflict
    ON agent_memory_conflicts(candidate_id)
    WHERE status = 'open';
    """)

    op.execute("""
    CREATE TABLE agent_memory_history (

        history_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

        memory_id UUID NOT NULL
            REFERENCES agent_memory_records(id),

        tenant_id VARCHAR(128) NOT NULL,

        version INTEGER NOT NULL,

        snapshot JSONB NOT NULL,

        change_reason TEXT,

        changed_by VARCHAR(128),

        trace_id VARCHAR(128),

        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        UNIQUE(memory_id, version)
    );
    """)

    op.execute("""
    CREATE INDEX ix_memory_history_lookup
    ON agent_memory_history (
        tenant_id,
        memory_id,
        version DESC
    );
    """)


def downgrade():

    op.execute("""
    DROP TABLE IF EXISTS agent_memory_history;
    """)

    op.execute("""
    DROP TABLE IF EXISTS agent_memory_conflicts;
    """)

    op.execute("""
    DROP TABLE IF EXISTS agent_memory_candidates;
    """)

    op.execute("""
    DROP TABLE IF EXISTS agent_memory_authority_policies;
    """)

    op.drop_column(
        "agent_memory_records",
        "last_verified_at",
    )

    op.drop_column(
        "agent_memory_records",
        "authority_rank",
    )

    op.drop_column(
        "agent_memory_records",
        "confidence",
    )

    op.drop_column(
        "agent_memory_records",
        "evidence",
    )

    op.drop_column(
        "agent_memory_records",
        "source_ref",
    )

    op.drop_column(
        "agent_memory_records",
        "source_type",
    )
