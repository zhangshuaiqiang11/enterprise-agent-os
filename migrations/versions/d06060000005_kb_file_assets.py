"""Link knowledge revisions to versioned file assets."""
import os
import sqlalchemy as sa
from alembic import op

revision = "d06060000005"
down_revision = "d06060000004"
branch_labels = depends_on = None


def upgrade():
    op.add_column("kb_revisions", sa.Column("asset_file_id", sa.String(64)), schema="iam")
    op.add_column("kb_revisions", sa.Column("asset_version", sa.Integer()), schema="iam")
    conn = op.get_bind()
    # Existing objects stay at their original keys. Register each distinct original once.
    conn.execute(sa.text("""
        INSERT INTO iam.asset_files
          (id, tenant_id, project_id, owner_id, filename, media_kind, mime_type, status, current_version)
        SELECT DISTINCT ON (r.object_key)
          'kb-' || md5(r.object_key), l.tenant_id, 'kb-' || l.id, l.owner_id,
          r.filename, CASE WHEN r.mime = 'application/pdf' THEN 'document'
                           WHEN r.mime LIKE 'image/%' THEN 'image' ELSE 'text' END,
          r.mime, 'published', 1
        FROM iam.kb_revisions r JOIN iam.kb_documents d ON d.id=r.document_id
        JOIN iam.kb_libraries l ON l.id=d.library_id
        ORDER BY r.object_key, r.created_at
    """))
    from packages.storage.file_security import get_default_bucket
    bucket = get_default_bucket()
    conn.execute(sa.text("""
        INSERT INTO iam.asset_file_versions
          (id, file_id, tenant_id, version, bucket, object_key, size_bytes, sha256, mime_type,
           metadata_json, uploaded_by)
        SELECT DISTINCT ON (r.object_key)
          'kv-' || md5(r.object_key), 'kb-' || md5(r.object_key), l.tenant_id, 1,
          :bucket, r.object_key,
          COALESCE((substring((r.steps->0->>'detail') from '^([0-9]+) B'))::integer, 0),
          r.digest, r.mime, '{}'::json, l.owner_id
        FROM iam.kb_revisions r JOIN iam.kb_documents d ON d.id=r.document_id
        JOIN iam.kb_libraries l ON l.id=d.library_id
        ORDER BY r.object_key, r.created_at
    """), {"bucket": bucket})
    # Legacy upload steps contain byte length. Zero denotes an unknown historical size.
    conn.execute(sa.text("""
        UPDATE iam.kb_revisions SET asset_file_id='kb-' || md5(object_key), asset_version=1
    """))
    op.alter_column("kb_revisions", "asset_file_id", nullable=False, schema="iam")
    op.alter_column("kb_revisions", "asset_version", nullable=False, schema="iam")
    op.create_foreign_key("fk_kb_revision_asset_version", "kb_revisions", "asset_file_versions",
                          ["asset_file_id", "asset_version"], ["file_id", "version"],
                          source_schema="iam", referent_schema="iam")


def downgrade():
    # Asset rows can have acquired grants or new versions. Retain them on downgrade.
    op.drop_constraint("fk_kb_revision_asset_version", "kb_revisions", schema="iam", type_="foreignkey")
    op.drop_column("kb_revisions", "asset_version", schema="iam")
    op.drop_column("kb_revisions", "asset_file_id", schema="iam")
