"""Disposable database transaction for knowledge-base integration tests."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from packages.database.session import build_database_url


@pytest.fixture
async def db():
    engine = create_async_engine(build_database_url(admin=True), hide_parameters=True)
    try:
        async with engine.connect() as conn, conn.begin() as outer:
            async with AsyncSession(
                bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False
            ) as session:
                yield session
            await outer.rollback()
    finally:
        await engine.dispose()
