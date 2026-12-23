"""day04_08_agent_memory

Revision ID: 2ec985e4a4ac
Revises: d04060000001
Create Date: 2026-12-23 21:06:40.944956

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "2ec985e4a4ac"
down_revision: Union[str, Sequence[str], None] = "d04060000001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade():

    op.execute("""
    CREATE TABLE agent_memory_records (

        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

        tenant_id VARCHAR(128) NOT NULL,

        scope VARCHAR(16) NOT NULL
            CHECK (scope IN ('private', 'shared')),

        owner_agent_id VARCHAR(128),

        namespace VARCHAR(128) NOT NULL,

        memory_key VARCHAR(256) NOT NULL,

        value JSONB NOT NULL,

        priority SMALLINT NOT NULL DEFAULT 50
            CHECK (priority BETWEEN 0 AND 100),

        sensitivity VARCHAR(24) NOT NULL DEFAULT 'internal'
            CHECK (
                sensitivity IN (
                    'public',
                    'internal',
                    'confidential',
                    'restricted'
                )
            ),

        version INTEGER NOT NULL DEFAULT 1,

        status VARCHAR(16) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'deleted')),

        source_agent_id VARCHAR(128) NOT NULL,

        source_task_id VARCHAR(128),

        source_trace_id VARCHAR(128),

        expires_at TIMESTAMPTZ,

        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        CONSTRAINT ck_memory_owner
        CHECK (
            (scope = 'private' AND owner_agent_id IS NOT NULL)
            OR
            (scope = 'shared' AND owner_agent_id IS NULL)
        ),

        CONSTRAINT uq_agent_memory_identity
        UNIQUE NULLS NOT DISTINCT (
            tenant_id,
            scope,
            owner_agent_id,
            namespace,
            memory_key
        )
    );
    """)

    op.execute("""
    CREATE INDEX ix_memory_tenant_scope
    ON agent_memory_records (
        tenant_id,
        scope,
        namespace,
        updated_at DESC
    );
    """)

    op.execute("""
    CREATE TABLE agent_memory_audit_events (

        event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

        tenant_id VARCHAR(128) NOT NULL,

        trace_id VARCHAR(128),

        task_id VARCHAR(128),

        actor_user_id VARCHAR(128),

        agent_id VARCHAR(128) NOT NULL,

        operation VARCHAR(24) NOT NULL,

        scope VARCHAR(16),

        memory_key VARCHAR(256),

        allowed BOOLEAN NOT NULL,

        reason VARCHAR(256),

        version INTEGER,

        token_estimate INTEGER,

        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """)

    op.execute("""
    CREATE INDEX ix_memory_audit_trace
    ON agent_memory_audit_events (
        tenant_id,
        trace_id,
        created_at
    );
    """)

    op.execute("""
    CREATE TABLE agent_memory_outbox (

        event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

        tenant_id VARCHAR(128) NOT NULL,

        memory_id UUID NOT NULL
            REFERENCES agent_memory_records(id),

        version INTEGER NOT NULL,

        event_type VARCHAR(32) NOT NULL,

        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

        claimed_at TIMESTAMPTZ,

        processed_at TIMESTAMPTZ,

        attempts INTEGER NOT NULL DEFAULT 0,

        last_error TEXT,

        UNIQUE(memory_id, version, event_type)
    );
    """)

    op.execute("""
    CREATE INDEX ix_memory_outbox_pending
    ON agent_memory_outbox (
        created_at
    )
    WHERE processed_at IS NULL;
    """)


def downgrade():

    op.execute("""
    DROP TABLE IF EXISTS agent_memory_outbox;
    """)

    op.execute("""
    DROP TABLE IF EXISTS agent_memory_audit_events;
    """)

    op.execute("""
    DROP TABLE IF EXISTS agent_memory_records;
    """)
