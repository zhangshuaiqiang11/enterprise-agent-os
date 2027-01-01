"""Initialize a fresh local PostgreSQL cluster without replacing existing data."""
import os
import argparse

import psycopg
from psycopg import sql
from dotenv import load_dotenv


def main():
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--grants", action="store_true", help="迁移后补齐基础 IAM 权限")
    args = parser.parse_args()
    env = os.environ
    if env["POSTGRES_DB"] != env["PLATFORM_DB_NAME"]:
        raise SystemExit("POSTGRES_DB 与 PLATFORM_DB_NAME 不一致，停止初始化")
    with psycopg.connect(
        host=env["PLATFORM_DB_HOST"],
        port=env["PLATFORM_DB_PORT"],
        dbname=env["POSTGRES_DB"],
        user=env["POSTGRES_USER"],
        password=env["POSTGRES_PASSWORD"],
        autocommit=True,
    ) as conn:
        if args.grants:
            role = sql.Identifier(env["PLATFORM_DB_USER"])
            for privilege, tables in (
                ("SELECT", ("tenants", "users", "roles", "permissions", "review_tasks", "quotes", "quote_grants", "iam_audit_logs")),
                ("SELECT, INSERT, DELETE", ("user_roles", "role_permissions")),
                ("INSERT", ("iam_audit_logs",)),
            ):
                for table in tables:
                    conn.execute(sql.SQL("GRANT {} ON TABLE iam.{} TO {}").format(
                        sql.SQL(privilege), sql.Identifier(table), role
                    ))
            print("基础 IAM 权限已补齐")
            return
        for role, password in (
            (env["PLATFORM_DB_USER"], env["PLATFORM_DB_PASSWORD"]),
            ("litellm", env["LITELLM_DB_PASSWORD"]),
        ):
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                ))
        conn.execute("CREATE SCHEMA IF NOT EXISTS iam")
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA iam TO {}").format(
            sql.Identifier(env["PLATFORM_DB_USER"])
        ))
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname='litellm'").fetchone():
            conn.execute("CREATE DATABASE litellm OWNER litellm")
    print("本地数据库角色和 schema 已准备好")


if __name__ == "__main__":
    main()
