import asyncio

from logging.config import fileConfig

from alembic import context

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine

from packages.database.session import (
    Base,
    build_database_url,
)

# 导入模型，确保所有表注册到 metadata
from packages.database import approvals, models
from packages.data_sources import models as data_source_models
from packages.knowledge import models as knowledge_models
from packages.knowledge import library_models
from packages.governance import asset_models, platform_models

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


target_metadata = Base.metadata


# 只管理 iam Schema
def include_name(name, type_, parent_names):

    if type_ == "schema":
        return name == "iam"

    return True


def run_migrations_offline():

    context.configure(
        url=build_database_url(admin=True),
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        include_name=include_name,
        version_table_schema="iam",
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        include_name=include_name,
        version_table_schema="iam",
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations():

    connectable = create_async_engine(
        build_database_url(admin=True),
        poolclass=pool.NullPool,
    )

    try:

        async with connectable.connect() as connection:

            await connection.run_sync(do_run_migrations)

    finally:

        await connectable.dispose()


if context.is_offline_mode():

    run_migrations_offline()

else:

    asyncio.run(run_async_migrations())
