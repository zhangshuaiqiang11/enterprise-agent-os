"""Create a PostgreSQL backup or restore into a pre-created, empty isolated database."""
import argparse
import os
from pathlib import Path
import subprocess
import psycopg
from packages.database.session import build_database_url


def connection_env():
    url = build_database_url(admin=True)
    env = dict(os.environ, PGHOST=url.host or "localhost", PGPORT=str(url.port or 5432),
               PGUSER=url.username or "", PGPASSWORD=url.password or "", PGDATABASE=url.database or "")
    return env


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("backup").add_argument("file", type=Path)
    restore = sub.add_parser("restore")
    restore.add_argument("file", type=Path)
    restore.add_argument("--database", required=True)
    restore.add_argument("--confirm-database", required=True)
    args = parser.parse_args()
    env = connection_env()
    if args.action == "backup":
        # Exclusive creation prevents overwriting an existing backup.
        fd = os.open(args.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out:
            subprocess.run(["pg_dump", "--format=custom"], env=env, stdout=out, check=True)
        subprocess.run(["pg_restore", "--list", str(args.file)], stdout=subprocess.DEVNULL, check=True)
        print("备份已生成并通过目录检查。")
    else:
        name = args.database
        if not name.startswith("agentos_drill_") or name != args.confirm_database or name == env["PGDATABASE"]:
            parser.error("仅允许明确确认的 agentos_drill_ 前缀独立数据库")
        env["PGDATABASE"] = name
        with psycopg.connect(host=env["PGHOST"], port=env["PGPORT"], user=env["PGUSER"],
                             password=env["PGPASSWORD"], dbname=name) as conn:
            count = conn.execute("""SELECT count(*) FROM pg_tables WHERE schemaname NOT IN
                ('pg_catalog','information_schema') AND schemaname NOT LIKE 'pg_toast%'""").fetchone()[0]
            if count:
                parser.error("目标数据库含有用户表，拒绝恢复")
        subprocess.run(["pg_restore", "--exit-on-error", "--single-transaction", "--no-owner",
                        "--no-privileges", "--dbname", name, str(args.file)], env=env, check=True)
        with psycopg.connect(host=env["PGHOST"], port=env["PGPORT"], user=env["PGUSER"],
                             password=env["PGPASSWORD"], dbname=name) as conn:
            revision = conn.execute("SELECT version_num FROM iam.alembic_version").fetchall()
        print("隔离库恢复完成，迁移版本", revision)


if __name__ == "__main__":
    main()
