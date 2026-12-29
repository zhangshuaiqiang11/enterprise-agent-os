from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.data_sources import query_service, service
from packages.data_sources.connectors import connectors
from packages.database.session import get_db
from packages.security.auth import get_current_user
from packages.services.user_service import Principal

router = APIRouter(prefix="/api/v1/data-sources", tags=["数据源"])
Session = Annotated[AsyncSession, Depends(get_db)]
Current = Annotated[Principal, Depends(get_current_user)]


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=128)
    kind: Literal["postgresql", "sqlite", "minio"]
    connection_ref: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")


@router.get("/connectors")
async def list_connectors(user: Current):
    if not service.can_manage(user):
        raise HTTPException(403, "缺少数据源管理权限")
    return {
        "items": [
            {"connection_ref": alias, "kind": item.kind}
            for alias, item in connectors(user.tenant_id).items()
        ]
    }


@router.get("/metrics")
async def metrics(db: Session, user: Current):
    return await service.metrics(db, user)


@router.get("")
async def list_sources(db: Session, user: Current):
    return await service.list_sources(db, user, catalog=False)


@router.get("/catalog")
async def catalog(db: Session, user: Current):
    return await service.list_sources(db, user, catalog=True)


@router.post("", status_code=201)
async def register(body: Registration, db: Session, user: Current):
    return await service.register(db, user, **body.model_dump())


@router.post("/{source_id}/test")
async def test_connection(source_id: str, db: Session, user: Current):
    return await service.inspect_source(db, user, source_id, discover=False)


@router.post("/{source_id}/discover")
async def discover(source_id: str, db: Session, user: Current):
    return await service.inspect_source(db, user, source_id, discover=True)


@router.put("/{source_id}/grants/{user_id}")
async def grant(source_id: str, user_id: str, db: Session, user: Current):
    return await service.change_grant(db, user, source_id, user_id, grant=True)


@router.delete("/{source_id}/grants/{user_id}")
async def revoke(source_id: str, user_id: str, db: Session, user: Current):
    return await service.change_grant(db, user, source_id, user_id, grant=False)


class SqlQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=200)


@router.post("/{source_id}/ask-sql")
async def ask_sql(
    source_id: Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,64}$")],
    body: SqlQuestion, db: Session, user: Current,
):
    return await query_service.ask(db, user, source_id, body.question)
