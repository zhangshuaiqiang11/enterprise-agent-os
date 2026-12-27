"""Metadata-only connectors. Browser input selects an alias, never a URL or a path."""

import json
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from packages.database.session import build_database_url
from packages.storage.client import create_storage_client
from packages.storage.file_security import get_default_bucket

# Driver messages may contain addresses, object keys, or credentials.
PROBE_ERRORS = (
    ValueError,
    KeyError,
    OSError,
    TimeoutError,
    SQLAlchemyError,
    sqlite3.Error,
    BotoCoreError,
    ClientError,
)


@dataclass(frozen=True)
class Connector:
    kind: str
    env: str | None = None
    schema: str = "public"


def connectors(tenant_id: str) -> dict[str, Connector]:
    registry = {
        "platform": Connector("postgresql", schema="iam"),
        "assets": Connector("minio"),
    }
    # e.g. {"shenzhen":{"sales":{"kind":"sqlite","env":"DATA_SOURCE_DSN_SALES"}}}
    try:
        configured = json.loads(os.getenv("DATA_SOURCE_CONNECTORS", "{}"))
    except json.JSONDecodeError:
        return registry
    entries = configured.get(tenant_id) if isinstance(configured, dict) else None
    if not isinstance(entries, dict):
        return registry
    for alias, spec in entries.items():
        if alias in registry or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", alias):
            continue
        if not isinstance(spec, dict) or spec.get("kind") not in ("postgresql", "sqlite"):
            continue
        env = spec.get("env")
        schema = spec.get("schema", "public")
        if not isinstance(env, str) or not re.fullmatch(r"DATA_SOURCE_DSN_[A-Z0-9_]+", env):
            continue
        if isinstance(schema, str) and 1 <= len(schema) <= 63 and os.getenv(env):
            registry[alias] = Connector(spec["kind"], env, schema)
    return registry


def _group_columns(rows) -> list[dict]:
    grouped = {}
    for i, (table, name, data_type) in enumerate(rows):
        if i >= 2000:
            raise ValueError("schema too large")
        grouped.setdefault(table, []).append({"name": name, "type": data_type or "unknown"})
    return [{"name": name, "columns": cols} for name, cols in grouped.items()]


def _postgres(connector: Connector, discover: bool) -> list[dict]:
    url = make_url(os.environ[connector.env]) if connector.env else build_database_url()
    if url.drivername not in ("postgresql", "postgresql+psycopg"):
        raise ValueError("invalid PostgreSQL driver")
    engine = create_engine(
        url.set(drivername="postgresql+psycopg"),
        poolclass=NullPool,
        connect_args={"connect_timeout": 3},
        hide_parameters=True,
    )
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        conn.execute(text("SET LOCAL statement_timeout = '5s'"))
        if not conn.scalar(
            text("SELECT has_schema_privilege(:schema, 'USAGE')"), {"schema": connector.schema}
        ):
            raise ValueError("schema inaccessible")
        if not discover:
            return []
        # The built-in account can see IAM tables. Only expose business metadata.
        query = """
            SELECT table_name, column_name, data_type FROM information_schema.columns
            WHERE table_schema = :schema
        """
        if not connector.env:
            query += " AND table_name IN ('asset_files', 'asset_file_versions', 'quotes', 'file_records')"
        query += " ORDER BY table_name, ordinal_position LIMIT 2001"
        return _group_columns(conn.execute(text(query), {"schema": connector.schema}))


def _sqlite(connector: Connector, discover: bool) -> list[dict]:
    path = Path(os.environ[connector.env]).resolve(strict=True)
    if not path.is_file():
        raise ValueError("expected a SQLite file")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)) as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
        if not discover:
            return []
        return _group_columns(
            conn.execute("""
            SELECT t.name, c.name, c.type
            FROM pragma_table_list AS t JOIN pragma_table_info(t.name) AS c
            WHERE t.schema = 'main' AND t.type = 'table' AND t.name NOT LIKE 'sqlite_%'
            ORDER BY t.name, c.cid LIMIT 2001
        """)
        )


def probe(connector: Connector, tenant_id: str, discover: bool) -> list[dict]:
    if connector.kind == "postgresql":
        return _postgres(connector, discover)
    if connector.kind == "sqlite":
        return _sqlite(connector, discover)
    if connector.kind != "minio" or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tenant_id):
        raise ValueError("invalid connector or tenant")
    with closing(create_storage_client()) as client:
        client.list_objects_v2(
            Bucket=get_default_bucket(), Prefix=f"tenants/{tenant_id}/", MaxKeys=1
        )
    # S3 object metadata has a fixed contract even when the tenant prefix is empty.
    if not discover:
        return []
    return _group_columns(
        [
            ("objects", "Key", "string"),
            ("objects", "Size", "integer"),
            ("objects", "LastModified", "timestamp"),
            ("objects", "ETag", "string"),
        ]
    )
