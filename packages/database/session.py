import os

from collections.abc import AsyncIterator

from dotenv import load_dotenv

from sqlalchemy import URL, MetaData

from sqlalchemy.orm import DeclarativeBase

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

load_dotenv()


# 1. 数据模型基类
class Base(DeclarativeBase):

    metadata = MetaData(schema="iam")


# 2. 构建数据库连接地址
def build_database_url(admin: bool = False) -> URL:

    if admin:
        username = os.environ["POSTGRES_USER"]
        password = os.environ["POSTGRES_PASSWORD"]

    else:
        username = os.environ["PLATFORM_DB_USER"]
        password = os.environ["PLATFORM_DB_PASSWORD"]

    return URL.create(
        drivername="postgresql+psycopg",
        username=username,
        password=password,
        host=os.environ["PLATFORM_DB_HOST"],
        port=int(os.environ["PLATFORM_DB_PORT"]),
        database=os.environ["PLATFORM_DB_NAME"],
    )


# 3. 创建数据库引擎
engine = create_async_engine(
    build_database_url(),
    echo=os.getenv("DB_ECHO", "false").lower() == "true",
    hide_parameters=True,
    pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
    max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "10")),
    pool_timeout=int(os.getenv("DB_POOL_TIMEOUT", "5")),
    pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "1800")),
    pool_pre_ping=True,
)


# 4. 创建 Session 工厂
SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


# 5. 每次请求获取独立 Session
async def get_db() -> AsyncIterator[AsyncSession]:

    async with SessionLocal() as session:

        yield session
